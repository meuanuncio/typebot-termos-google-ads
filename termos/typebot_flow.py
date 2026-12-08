# -*- coding: utf-8 -*-
"""
Gera o Typebot diário de decisões sobre os termos de pesquisa e lê as respostas.

Por termo, dentro do Typebot:
  1. Texto com o termo + métricas (+ sugestão de grupo e aviso de duplicata)
  2. Botões: Ignorar / Positivar / Negativar / (Pausar palavra) / 💡 Tema conteúdo
     - Positivar -> confirmar -> multi-seleção de grupos de anúncios
     - Negativar -> todas as campanhas / escolher campanha / só em grupo(s) -> próximo termo
     - Pausar    -> multi-seleção das palavras ativas iguais ao termo (só aparece se existir)

Depois um 2º Typebot (confirmação) mostra a tabela de ações e pede Confirmar / Corrigir / Cancelar.
Nada é gravado no Google Ads antes da confirmação.
"""
import json

import requests

from . import apoio, config, estado, gads, notificar

EMOJI_ACAO = {"positivar": "✅ Positivar", "negativar": "🚫 Negativar",
              "negativar_grupo": "🚫 Negativar (grupo)", "pausar": "⏸️ Pausar palavra"}

ACAO_IGNORAR = "Ignorar"
ACAO_POSITIVAR = "Positivar"
ACAO_NEGATIVAR = "Negativar"
ACAO_TEMA = "💡 Tema conteúdo"
ACAO_PAUSAR = "⏸️ Pausar palavra"
ESCOPO_TODAS = "Todas as campanhas ativas"
ESCOPO_ESCOLHER = "Escolher campanha"
ESCOPO_GRUPO = "Só em um grupo de anúncios"


# ── helpers de montagem do grafo ─────────────────────────────────────────────

def _slug(texto):
    out = []
    for ch in texto.lower():
        if ch.isalnum():
            out.append(ch)
        elif out and out[-1] != "_":
            out.append("_")
    return "".join(out).strip("_")[:40]


def _texto_block(bid, texto):
    return {"id": bid, "type": "text",
            "content": {"richText": [{"id": bid + "_r", "type": "p", "children": [{"text": texto}]}]}}


class Grafo:
    """Acumula groups/edges/variables e liga saídas (blocos ou itens) a groups de destino."""

    def __init__(self):
        self.groups, self.edges, self.variables = [], [], []
        self._reg = {}
        self.pendentes = []  # saídas que ainda precisam ser ligadas ao próximo group

    def bloco(self, obj):
        self._reg[(obj["id"], None)] = obj
        return obj

    def item(self, block_id, obj):
        self._reg[(block_id, obj["id"])] = obj
        return obj

    def var(self, vid, nome):
        self.variables.append({"id": vid, "name": nome, "isSessionVariable": False})

    def liga(self, bloco_id, item_id, destino, edge_id):
        self.edges.append({"id": edge_id,
                           "from": {"blockId": bloco_id, **({"itemId": item_id} if item_id else {})},
                           "to": {"groupId": destino}})
        self._reg[(bloco_id, item_id)]["outgoingEdgeId"] = edge_id

    def fechar_pendentes(self, proximo):
        for i, (bid, iid) in enumerate(self.pendentes):
            self.liga(bid, iid, proximo, f"edge_{bid}_{iid or 'x'}_{proximo}_{i}")
        self.pendentes.clear()


def _choice(g, bid, labels_ids, var_id, multi=False):
    """Bloco de escolha com itens registrados. labels_ids = [(item_id, conteúdo)]"""
    itens = [{"id": i, "content": c} for i, c in labels_ids]
    opts = {"variableId": var_id}
    if multi:
        opts["isMultipleChoice"] = True
    obj = {"id": bid, "type": "choice input", "items": itens, "options": opts}
    g.bloco(obj)
    for it in itens:
        g.item(bid, it)
    return obj, {it["id"]: it for it in itens}


# ── Typebot API ──────────────────────────────────────────────────────────────

def _headers(cfg):
    return {"Authorization": f"Bearer {cfg['token']}", "Content-Type": "application/json"}


def _publicar(nome, public_id_base, events, grafo):
    """Cria o typebot, grava o fluxo e publica. Se o publicId já existir, tenta -v2, -v3... Devolve (id, public_id)."""
    cfg = config.typebot_cfg()
    corpo = {"workspaceId": cfg["workspace_id"], "typebot": {"name": nome}}
    if cfg["folder_id"]:
        corpo["typebot"]["folderId"] = cfg["folder_id"]
    r = requests.post(f"{cfg['builder']}/api/v1/typebots", headers=_headers(cfg), json=corpo, timeout=60)
    r.raise_for_status()
    typebot_id = r.json()["typebot"]["id"]

    public_id, tentativa = public_id_base, 1
    while True:
        payload = {"typebot": {
            "version": "6.1", "id": typebot_id, "name": nome, "publicId": public_id,
            "settings": {"typingEmulation": {"enabled": False}},
            "events": events, "groups": grafo.groups, "edges": grafo.edges, "variables": grafo.variables,
        }}
        r = requests.patch(f"{cfg['builder']}/api/v1/typebots/{typebot_id}", headers=_headers(cfg),
                           json=payload, timeout=60)
        if r.status_code == 400 and "Public id not available" in r.text:
            tentativa += 1
            public_id = f"{public_id_base}-v{tentativa}"
            continue
        r.raise_for_status()
        break
    r = requests.post(f"{cfg['builder']}/api/v1/typebots/{typebot_id}/publish", headers=_headers(cfg),
                      json={}, timeout=60)
    r.raise_for_status()
    return typebot_id, public_id


def _resultado_mais_recente(typebot_id):
    cfg = config.typebot_cfg()
    r = requests.get(f"{cfg['builder']}/api/v1/typebots/{typebot_id}/results", headers=_headers(cfg), timeout=60)
    r.raise_for_status()
    resultados = r.json().get("results", [])
    return sorted(resultados, key=lambda x: x["createdAt"])[-1] if resultados else None


def esta_completo(typebot_id):
    res = _resultado_mais_recente(typebot_id)
    return bool(res and res.get("isCompleted"))


def _start(primeiro_group):
    return ([{"id": "evt_start", "outgoingEdgeId": "edge_start",
              "graphCoordinates": {"x": 0, "y": 0}, "type": "start"}],
            {"id": "edge_start", "from": {"eventId": "evt_start"}, "to": {"groupId": primeiro_group}})


# ── 1) Typebot de decisões ───────────────────────────────────────────────────

def montar_fluxo_decisoes(data, contas, fonte_termos=None, fonte_grupos=None):
    """Monta (grafo, mapping) a partir dos termos do dia. As fontes são injetáveis para teste."""
    fonte_termos = fonte_termos or (lambda cid: gads.buscar_termos(cid, since=data, until=data))
    fonte_grupos = fonte_grupos or gads.listar_grupos
    g = Grafo()
    mapping = {"data": data, "contas": []}
    primeiro = None
    limite = config.LIMITE_TERMOS_POR_CONTA

    for ci, c in enumerate(contas):
        nome, cid = c["nome"], c["customer_id"]
        termos = fonte_termos(cid)
        if not termos:
            continue
        if "erro" in termos[0]:
            print(f"⚠️  {nome}: erro ao buscar termos: {termos[0]['erro']}")
            continue
        candidatos = [t for t in termos if t["status"] == "NONE"]
        if not candidatos:
            continue
        candidatos.sort(key=lambda t: (t.get("conversoes", 0), t.get("gasto", 0), t["cliques"], t["impressoes"]),
                        reverse=True)
        total = len(candidatos)
        existentes = apoio.palavras_existentes(cid)
        grupos_ativos = fonte_grupos(cid)
        if not grupos_ativos:
            continue
        campanhas = sorted({(x["campaign_id"], x["campaign_name"]) for x in grupos_ativos}, key=lambda x: x[1])
        cmap = {"nome": nome, "customer_id": cid, "termos": [], "grupos_ativos": grupos_ativos,
                "campanhas_ativas": [{"id": i, "nome": n} for i, n in campanhas]}

        aviso = f"\n(mostrando {limite} de {total} termos, os de maior conversão/gasto primeiro)" if total > limite else ""
        hdr = f"g_c{ci}_hdr"
        hdr_blk = g.bloco(_texto_block(f"b_c{ci}_hdr", f"📋 Termos de {nome} - {data}{aviso}"))
        g.groups.append({"id": hdr, "title": f"Conta: {nome}",
                         "graphCoordinates": {"x": 0, "y": ci * 4000}, "blocks": [hdr_blk]})
        g.fechar_pendentes(hdr)
        primeiro = primeiro or hdr
        g.pendentes.append((hdr_blk["id"], None))

        for ti, t in enumerate(candidatos[:limite]):
            _grupo_termo(g, ci, ti, nome, cid, t, existentes, grupos_ativos, campanhas, cmap)
        mapping["contas"].append(cmap)

    return g, mapping, primeiro


def _grupo_termo(g, ci, ti, nome, cid, t, existentes, grupos_ativos, campanhas, cmap):
    termo, cliques, imp = t["termo"], t["cliques"], t["impressoes"]
    p = f"c{ci}_t{ti}"
    gid, bchoice, var_acao = f"g_{p}", f"b_{p}_acao", f"var_{p}_acao"
    sl = f"{_slug(nome)}_t{ti}_{_slug(termo)}"

    texto = f"🔍 \"{termo}\"\n👁️ {imp} imp" + (f" · 🖱️ {cliques} cliques" if cliques else "")
    if cliques or t.get("gasto"):
        texto += f" · 💰 R$ {t.get('gasto', 0):.2f}".replace(".", ",") + f" · 🎯 {t.get('conversoes', 0)} conv"
    if t.get("campanha"):
        texto += f"\n📍 Apareceu em: {t['campanha']} / {t.get('grupo', '?')}"
    sug = apoio.sugerir_grupo(cid, termo)
    if sug:
        texto += f"\n💡 Sugestão de grupo: {sug}"
    av = apoio.aviso_duplicata(existentes, termo)
    if av:
        texto += f"\n{av}"
    if gads.validar_keyword(termo):
        texto += (f"\n⚠️ Longo demais para positivar ({len(termo.split())} palavras, máx. 10; "
                  f"{len(termo)} caracteres, máx. 80). Ignore, ou use uma versão curta.")
    g.var(var_acao, f"{sl}_acao")

    labels_pausar, lookup_pausar = apoio.opcoes_pausar(existentes, termo)
    itens = [(f"i_{p}_ign", ACAO_IGNORAR), (f"i_{p}_pos", ACAO_POSITIVAR), (f"i_{p}_neg", ACAO_NEGATIVAR)]
    if labels_pausar:
        itens.append((f"i_{p}_paus", ACAO_PAUSAR))
    itens.append((f"i_{p}_tema", ACAO_TEMA))
    choice, it = _choice(g, bchoice, itens, var_acao)
    g.groups.append({"id": gid, "title": f"{nome} - termo {ti+1}",
                     "graphCoordinates": {"x": 300 + ti * 300, "y": ci * 4000},
                     "blocks": [_texto_block(f"b_{p}_txt", texto), choice]})
    g.fechar_pendentes(gid)

    tm = {"termo": termo, "impressoes": imp, "cliques": cliques, "var_acao": var_acao, "var_destino": None,
          "var_escopo": None, "var_campanha": None, "var_neggrupo": None, "var_pausar": None}
    labels_destino, _ = apoio.opcoes_destino(grupos_ativos)

    # Positivar -> confirmação intermediária -> multi-seleção de grupos
    gid_intro, gid_pos = f"g_{p}_pos_intro", f"g_{p}_pos"
    g.var(f"var_{p}_pos_intro", f"{sl}_pos_intro")
    intro, iit = _choice(g, f"b_{p}_pos_intro_choice",
                         [(f"i_{p}_pos_seguir", "Selecionar grupos"), (f"i_{p}_pos_voltar", "↩️ Voltar")],
                         f"var_{p}_pos_intro")
    g.groups.append({"id": gid_intro, "title": f"{nome} - termo {ti+1} - confirmar positivar",
                     "graphCoordinates": {"x": 600 + ti * 300, "y": ci * 4000 + 600}, "blocks": [intro]})
    g.liga(bchoice, it[f"i_{p}_pos"]["id"], gid_intro, f"edge_{p}_pos")
    g.liga(intro["id"], f"i_{p}_pos_voltar", gid, f"edge_{p}_pos_voltar")
    g.var(f"var_{p}_destino", f"{sl}_destino")
    pos, _ = _choice(g, f"b_{p}_pos_choice", [(f"i_{p}_g{i}", lab) for i, lab in enumerate(labels_destino)],
                     f"var_{p}_destino", multi=True)
    g.groups.append({"id": gid_pos, "title": f"{nome} - termo {ti+1} - grupo destino",
                     "graphCoordinates": {"x": 900 + ti * 300, "y": ci * 4000 + 600},
                     "blocks": [_texto_block(f"b_{p}_pos_txt",
                                "Em quais grupos de anúncios positivar? (pode escolher mais de um; "
                                "\"Todas as campanhas\" aplica o mesmo grupo em cada campanha)"), pos]})
    g.liga(intro["id"], f"i_{p}_pos_seguir", gid_pos, f"edge_{p}_pos_seguir")
    g.pendentes.append((pos["id"], None))
    tm["var_destino"] = f"var_{p}_destino"

    # Negativar -> escopo
    gid_neg, neg_id = f"g_{p}_neg", f"b_{p}_neg_choice"
    g.var(f"var_{p}_escopo", f"{sl}_escopo")
    neg, nit = _choice(g, neg_id, [(f"i_{p}_negtodas", ESCOPO_TODAS), (f"i_{p}_negescolher", ESCOPO_ESCOLHER),
                                   (f"i_{p}_neggrupo", ESCOPO_GRUPO), (f"i_{p}_neg_voltar", "↩️ Voltar")],
                       f"var_{p}_escopo")
    g.groups.append({"id": gid_neg, "title": f"{nome} - termo {ti+1} - escopo negativa",
                     "graphCoordinates": {"x": 600 + ti * 300, "y": ci * 4000 + 1200},
                     "blocks": [_texto_block(f"b_{p}_neg_txt", "Negativar em todas as campanhas ativas ou escolher uma?"), neg]})
    g.liga(bchoice, it[f"i_{p}_neg"]["id"], gid_neg, f"edge_{p}_neg")
    g.liga(neg_id, f"i_{p}_neg_voltar", gid, f"edge_{p}_neg_voltar")
    tm["var_escopo"] = f"var_{p}_escopo"

    # Negativar -> escolher campanha
    gid_camp, camp_id = f"g_{p}_negcamp", f"b_{p}_camp_choice"
    g.var(f"var_{p}_campanha", f"{sl}_campanha")
    itens_c = [(f"i_{p}_camp{ci2}", cname) for ci2, (_, cname) in enumerate(campanhas)] + [(f"i_{p}_camp_voltar", "↩️ Voltar")]
    camp, _ = _choice(g, camp_id, itens_c, f"var_{p}_campanha")
    g.groups.append({"id": gid_camp, "title": f"{nome} - termo {ti+1} - qual campanha",
                     "graphCoordinates": {"x": 900 + ti * 300, "y": ci * 4000 + 1200},
                     "blocks": [_texto_block(f"b_{p}_camp_txt", "Em qual campanha negativar?"), camp]})
    g.liga(neg_id, f"i_{p}_negescolher", gid_camp, f"edge_{p}_negcamp")
    g.liga(camp_id, f"i_{p}_camp_voltar", gid, f"edge_{p}_camp_voltar")
    for ci2 in range(len(campanhas)):
        g.pendentes.append((camp_id, f"i_{p}_camp{ci2}"))
    tm["var_campanha"] = f"var_{p}_campanha"

    # Negativar -> só em grupo(s) de anúncios
    gid_ng, ng_id = f"g_{p}_neggrupo", f"b_{p}_neggrp_choice"
    g.var(f"var_{p}_neggrupo", f"{sl}_neggrupo")
    ng, _ = _choice(g, ng_id, [(f"i_{p}_ng{i}", lab) for i, lab in enumerate(labels_destino)],
                    f"var_{p}_neggrupo", multi=True)
    g.groups.append({"id": gid_ng, "title": f"{nome} - termo {ti+1} - negativa de grupo",
                     "graphCoordinates": {"x": 900 + ti * 300, "y": ci * 4000 + 1800},
                     "blocks": [_texto_block(f"b_{p}_neggrp_txt",
                                "Em quais grupos de anúncios negativar? (pode escolher mais de um; "
                                "\"Todas as campanhas\" aplica o mesmo grupo em cada campanha)"), ng]})
    g.liga(neg_id, f"i_{p}_neggrupo", gid_ng, f"edge_{p}_neggrupo")
    g.pendentes.append((ng_id, None))
    tm["var_neggrupo"] = f"var_{p}_neggrupo"

    # Pausar palavra (só se o termo coincide com palavra ativa)
    if labels_pausar:
        gid_pz, pz_id = f"g_{p}_pausar", f"b_{p}_paus_choice"
        g.var(f"var_{p}_pausar", f"{sl}_pausar")
        pz, _ = _choice(g, pz_id, [(f"i_{p}_pz{i}", lab) for i, lab in enumerate(labels_pausar)],
                        f"var_{p}_pausar", multi=True)
        g.groups.append({"id": gid_pz, "title": f"{nome} - termo {ti+1} - pausar palavra",
                         "graphCoordinates": {"x": 600 + ti * 300, "y": ci * 4000 + 2400},
                         "blocks": [_texto_block(f"b_{p}_paus_txt", "Qual palavra pausar? (pode escolher mais de uma)"), pz]})
        g.liga(bchoice, it[f"i_{p}_paus"]["id"], gid_pz, f"edge_{p}_pausar")
        g.pendentes.append((pz_id, None))
        tm["var_pausar"] = f"var_{p}_pausar"
        tm["pausar_opcoes"] = {lab: [{k: h[k] for k in ("adgroup_id", "criterion_id", "campaign_name",
                                                         "adgroup_name", "match")} for h in hs]
                               for lab, hs in lookup_pausar.items()}

    # saídas que seguem direto para o próximo termo
    g.pendentes.append((neg_id, f"i_{p}_negtodas"))
    g.pendentes.append((bchoice, f"i_{p}_ign"))
    g.pendentes.append((bchoice, f"i_{p}_tema"))
    cmap["termos"].append(tm)


def gerar(data, contas=None):
    contas = contas or config.carregar_contas()
    g, mapping, primeiro = montar_fluxo_decisoes(data, contas)
    if primeiro is None:
        print("Nenhuma conta com termos candidatos nesse dia. Nada a gerar.")
        return None
    g.groups.append({"id": "g_fim", "title": "Fim", "graphCoordinates": {"x": 0, "y": len(contas) * 4000 + 1000},
                     "blocks": [_texto_block("b_fim_txt", "✅ Obrigado! Suas respostas foram registradas.")]})
    g.fechar_pendentes("g_fim")
    events, edge0 = _start(primeiro)
    g.edges.insert(0, edge0)

    typebot_id, public_id = _publicar(f"Termos {data}", f"termos-{data}", events, g)
    mapping["typebot_id"], mapping["public_id"] = typebot_id, public_id
    config.caminho_estado(config.MAPPING_TPL, data).write_text(
        json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")

    link = f"{config.typebot_cfg()['viewer']}/{public_id}"
    print(f"✅ Typebot criado: Termos {data} ({typebot_id})\n🔗 Link: {link}")
    notificar.enviar(f"🔍 *Termos de pesquisa - {data}*\n\nResponda aqui para aplicar as positivas/negativas de hoje:\n{link}")
    return link


# ── leitura das respostas ────────────────────────────────────────────────────

def _split_destinos(raw, labels_validos):
    """Separa o valor do multi-select (itens unidos por ', ') em rótulos. Não dá para usar split(',') ingênuo:
    o nome de um grupo pode conter vírgula. Casa do maior rótulo para o menor."""
    raw = (raw or "").strip()
    if not raw:
        return []
    ordenados = sorted(labels_validos, key=len, reverse=True)
    saida = []
    while raw:
        for label in ordenados:
            if raw == label:
                saida.append(label)
                raw = ""
                break
            if raw.startswith(label + ", "):
                saida.append(label)
                raw = raw[len(label) + 2:]
                break
        else:
            if ", " in raw:
                pedaco, raw = raw.split(", ", 1)
            else:
                pedaco, raw = raw, ""
            saida.append(pedaco.strip())
    return saida


def montar_linhas(mapping, resultado):
    """mapping (salvo na geração) + resultado do Typebot -> (linhas de ação, temas de conteúdo)."""
    valores = {v["id"]: v.get("value") for v in resultado["variables"]}
    linhas, temas = [], []
    for c in mapping["contas"]:
        nome, cid = c["nome"], c["customer_id"]
        _, lookup_destino = apoio.opcoes_destino(c["grupos_ativos"])
        camp_por_nome = {x["nome"]: x["id"] for x in c["campanhas_ativas"]}
        for t in c["termos"]:
            acao = valores.get(t["var_acao"])
            if not acao or acao == ACAO_IGNORAR:
                continue
            if acao == ACAO_TEMA:
                temas.append({"conta": nome, "customer_id": cid, "termo": t["termo"], "data": mapping["data"]})
            elif acao == ACAO_POSITIVAR:
                dest = _split_destinos(valores.get(t["var_destino"]), lookup_destino.keys())
                linhas.extend(apoio.linhas_positivar(nome, cid, t["termo"], dest, lookup_destino))
            elif acao == ACAO_PAUSAR:
                lookup_p = dict(t.get("pausar_opcoes") or {})
                esc = _split_destinos(valores.get(t.get("var_pausar")), lookup_p.keys())
                linhas.extend(apoio.linhas_pausar(nome, cid, t["termo"], esc, lookup_p))
            elif acao == ACAO_NEGATIVAR:
                escopo = valores.get(t["var_escopo"])
                if escopo == ESCOPO_GRUPO:
                    esc = _split_destinos(valores.get(t.get("var_neggrupo")), lookup_destino.keys())
                    linhas.extend(apoio.linhas_positivar(nome, cid, t["termo"], esc, lookup_destino,
                                                         acao="negativar_grupo"))
                    continue
                if escopo == ESCOPO_ESCOLHER:
                    onde = valores.get(t["var_campanha"], "?")
                    ids = [camp_por_nome[onde]] if onde in camp_por_nome else []
                else:
                    onde = ESCOPO_TODAS
                    ids = [x["id"] for x in c["campanhas_ativas"]]
                linhas.append({"conta": nome, "customer_id": cid, "acao": "negativar", "termo": t["termo"],
                               "onde": onde, "campaign_ids": ids})
    return linhas, temas


def imprimir_linhas(linhas):
    print(f"\n{'Conta':<25} {'Ação':<22} {'Termo':<35} Onde")
    print("-" * 110)
    for l in linhas:
        print(f"{l['conta']:<25} {EMOJI_ACAO[l['acao']]:<22} {l['termo']:<35} {l['onde']}")


def ler(data):
    mapping = json.loads(config.caminho_estado(config.MAPPING_TPL, data).read_text(encoding="utf-8"))
    resultado = _resultado_mais_recente(mapping["typebot_id"])
    if not resultado:
        print("Nenhuma resposta registrada ainda.")
        return
    linhas, temas = montar_linhas(mapping, resultado)
    estado.salvar_temas_conteudo(temas)
    if temas:
        print(f"💡 {len(temas)} termo(s) marcado(s) como Tema conteúdo (estado/temas_conteudo.jsonl)")
    if not linhas:
        print("Nenhuma ação (positivar/negativar/pausar) selecionada.")
        return
    imprimir_linhas(linhas)
    config.caminho_estado(config.RESPOSTAS_TPL, data).write_text(
        json.dumps(linhas, ensure_ascii=False, indent=2), encoding="utf-8")


# ── 2) Typebot de confirmação ────────────────────────────────────────────────

def _carregar(modelo, data):
    return json.loads(config.caminho_estado(modelo, data).read_text(encoding="utf-8"))


def _dados_conta_mapping(data, customer_id):
    for c in _carregar(config.MAPPING_TPL, data)["contas"]:
        if c["customer_id"] == customer_id:
            return c["grupos_ativos"], c["campanhas_ativas"]
    return [], []


def _termo_mapping(data, customer_id, termo):
    for c in _carregar(config.MAPPING_TPL, data)["contas"]:
        if c["customer_id"] == customer_id:
            for t in c["termos"]:
                if t["termo"] == termo:
                    return t
    return {}


def gerar_confirmacao(data, ciclo=1):
    """Tabela de ações pendentes + Confirmar / Corrigir alguma linha / Cancelar. 'Corrigir' deixa escolher a
    linha e refaz a pergunta completa daquele termo; ler_confirmacao() detecta e um novo ciclo é gerado."""
    linhas = _carregar(config.RESPOSTAS_TPL, data)
    if not linhas:
        print("Nenhuma ação pendente - não há nada para confirmar.")
        return None
    labels = [f"{i+1}. {EMOJI_ACAO[l['acao']]} | {l['conta']} | \"{l['termo']}\" → {l['onde']}"
              for i, l in enumerate(linhas)]
    tabela = (f"📋 *Confirmação dos ajustes - {data} (ciclo {ciclo})*\n\n" + "\n".join(labels)
              + "\n\nConfirma a aplicação desses ajustes no Google Ads?")

    g = Grafo()
    g.var("var_confirmacao", "confirmacao")
    g.var("var_linha_escolhida", "linha_escolhida")
    ch, cit = _choice(g, "b_confirmacao_choice",
                      [("i_confirmar", "✅ Confirmar e aplicar"), ("i_corrigir", "✏️ Corrigir alguma linha"),
                       ("i_cancelar", "❌ Cancelar")], "var_confirmacao")
    g.groups.append({"id": "g_tabela", "title": "Tabela", "graphCoordinates": {"x": 0, "y": 0},
                     "blocks": [_texto_block("b_tabela_txt", tabela), ch]})
    g.groups.append({"id": "g_fim_ok", "title": "Confirmado", "graphCoordinates": {"x": 300, "y": -300},
                     "blocks": [_texto_block("b_fim_ok_txt", "✅ Aplicando os ajustes agora. Você será avisado quando terminar!")]})
    g.groups.append({"id": "g_fim_cancel", "title": "Cancelado", "graphCoordinates": {"x": 300, "y": 300},
                     "blocks": [_texto_block("b_fim_cancel_txt", "❌ Cancelado. Nenhum ajuste será aplicado.")]})
    g.liga("b_confirmacao_choice", "i_confirmar", "g_fim_ok", "edge_confirmar")
    g.liga("b_confirmacao_choice", "i_cancelar", "g_fim_cancel", "edge_cancelar")

    linha_ch, lit = _choice(g, "b_linha_choice", [(f"i_linha{i}", lab) for i, lab in enumerate(labels)],
                            "var_linha_escolhida")
    g.groups.append({"id": "g_escolher_linha", "title": "Escolher linha pra corrigir",
                     "graphCoordinates": {"x": 300, "y": 0},
                     "blocks": [_texto_block("b_escolher_linha_txt", "Qual linha você quer corrigir?"), linha_ch]})
    g.liga("b_confirmacao_choice", "i_corrigir", "g_escolher_linha", "edge_corrigir")
    g.groups.append({"id": "g_fim_corr", "title": "Correção registrada", "graphCoordinates": {"x": 1200, "y": 0},
                     "blocks": [_texto_block("b_fim_corr_txt", "Anotado! A tabela será ajustada e você receberá um novo link para revisar.")]})

    for i, l in enumerate(linhas):
        grupos_ativos, campanhas = _dados_conta_mapping(data, l["customer_id"])
        opcoes_p = _termo_mapping(data, l["customer_id"], l["termo"]).get("pausar_opcoes") or {}
        p = f"corr{i}"
        g.var(f"var_{p}_acao", f"{p}_acao")
        itens = [(f"i_{p}_ign", ACAO_IGNORAR), (f"i_{p}_pos", ACAO_POSITIVAR), (f"i_{p}_neg", ACAO_NEGATIVAR)]
        if opcoes_p:
            itens.append((f"i_{p}_paus", ACAO_PAUSAR))
        itens.append((f"i_{p}_tema", ACAO_TEMA))
        acao_ch, _ = _choice(g, f"b_{p}_acao_choice", itens, f"var_{p}_acao")
        g.groups.append({"id": f"g_{p}_acao", "title": f"Corrigir linha {i+1} - ação",
                         "graphCoordinates": {"x": 600 + i * 300, "y": -600},
                         "blocks": [_texto_block(f"b_{p}_txt", f"🔍 \"{l['termo']}\" ({l['conta']}) - nova decisão:"), acao_ch]})
        g.liga("b_linha_choice", f"i_linha{i}", f"g_{p}_acao", f"edge_linha{i}")
        g.liga(f"b_{p}_acao_choice", f"i_{p}_ign", "g_fim_corr", f"edge_{p}_ign")
        g.liga(f"b_{p}_acao_choice", f"i_{p}_tema", "g_fim_corr", f"edge_{p}_tema")
        labels_destino, _ = apoio.opcoes_destino(grupos_ativos)

        g.var(f"var_{p}_destino", f"{p}_destino")
        pos, _ = _choice(g, f"b_{p}_pos_choice", [(f"i_{p}_g{k}", lab) for k, lab in enumerate(labels_destino)],
                         f"var_{p}_destino", multi=True)
        g.groups.append({"id": f"g_{p}_pos", "title": f"Corrigir linha {i+1} - grupo destino",
                         "graphCoordinates": {"x": 900 + i * 300, "y": -900},
                         "blocks": [_texto_block(f"b_{p}_pos_txt", "Em quais grupos positivar? (pode escolher mais de um)"), pos]})
        g.liga(f"b_{p}_acao_choice", f"i_{p}_pos", f"g_{p}_pos", f"edge_{p}_pos")
        g.liga(f"b_{p}_pos_choice", None, "g_fim_corr", f"edge_{p}_pos_fim")

        g.var(f"var_{p}_escopo", f"{p}_escopo")
        neg, _ = _choice(g, f"b_{p}_neg_choice", [(f"i_{p}_negtodas", ESCOPO_TODAS),
                                                  (f"i_{p}_negescolher", ESCOPO_ESCOLHER),
                                                  (f"i_{p}_neggrupo", ESCOPO_GRUPO)], f"var_{p}_escopo")
        g.groups.append({"id": f"g_{p}_neg", "title": f"Corrigir linha {i+1} - escopo negativa",
                         "graphCoordinates": {"x": 900 + i * 300, "y": -300},
                         "blocks": [_texto_block(f"b_{p}_neg_txt", "Negativar em todas as campanhas ativas ou escolher uma?"), neg]})
        g.liga(f"b_{p}_acao_choice", f"i_{p}_neg", f"g_{p}_neg", f"edge_{p}_neg")
        g.liga(f"b_{p}_neg_choice", f"i_{p}_negtodas", "g_fim_corr", f"edge_{p}_negtodas")

        g.var(f"var_{p}_campanha", f"{p}_campanha")
        itens_c = [(f"i_{p}_camp{k}", camp["nome"]) for k, camp in enumerate(campanhas)]
        camp_ch, _ = _choice(g, f"b_{p}_camp_choice", itens_c, f"var_{p}_campanha")
        g.groups.append({"id": f"g_{p}_camp", "title": f"Corrigir linha {i+1} - qual campanha",
                         "graphCoordinates": {"x": 1200 + i * 300, "y": -300},
                         "blocks": [_texto_block(f"b_{p}_camp_txt", "Em qual campanha negativar?"), camp_ch]})
        g.liga(f"b_{p}_neg_choice", f"i_{p}_negescolher", f"g_{p}_camp", f"edge_{p}_negcamp")
        for k in range(len(campanhas)):
            g.liga(f"b_{p}_camp_choice", f"i_{p}_camp{k}", "g_fim_corr", f"edge_{p}_camp_fim_{k}")

        g.var(f"var_{p}_neggrupo", f"{p}_neggrupo")
        ng, _ = _choice(g, f"b_{p}_ng_choice", [(f"i_{p}_ng{k}", lab) for k, lab in enumerate(labels_destino)],
                        f"var_{p}_neggrupo", multi=True)
        g.groups.append({"id": f"g_{p}_ng", "title": f"Corrigir linha {i+1} - negativa de grupo",
                         "graphCoordinates": {"x": 1200 + i * 300, "y": 300},
                         "blocks": [_texto_block(f"b_{p}_ng_txt", "Em quais grupos negativar? (pode escolher mais de um)"), ng]})
        g.liga(f"b_{p}_neg_choice", f"i_{p}_neggrupo", f"g_{p}_ng", f"edge_{p}_negng")
        g.liga(f"b_{p}_ng_choice", None, "g_fim_corr", f"edge_{p}_ng_fim")

        if opcoes_p:
            g.var(f"var_{p}_pausar", f"{p}_pausar")
            pz, _ = _choice(g, f"b_{p}_pz_choice", [(f"i_{p}_pz{k}", lab) for k, lab in enumerate(opcoes_p)],
                            f"var_{p}_pausar", multi=True)
            g.groups.append({"id": f"g_{p}_pz", "title": f"Corrigir linha {i+1} - pausar palavra",
                             "graphCoordinates": {"x": 900 + i * 300, "y": 600},
                             "blocks": [_texto_block(f"b_{p}_pz_txt", "Qual palavra pausar? (pode escolher mais de uma)"), pz]})
            g.liga(f"b_{p}_acao_choice", f"i_{p}_paus", f"g_{p}_pz", f"edge_{p}_pausar")
            g.liga(f"b_{p}_pz_choice", None, "g_fim_corr", f"edge_{p}_pz_fim")

    events, edge0 = _start("g_tabela")
    g.edges.insert(0, edge0)
    typebot_id, public_id = _publicar(f"Confirmação Termos {data} (ciclo {ciclo})",
                                      f"confirmacao-termos-{data}-c{ciclo}", events, g)
    config.caminho_estado(config.CONFIRMACAO_TPL, data).write_text(
        json.dumps({"typebot_id": typebot_id, "public_id": public_id, "ciclo": ciclo, "labels_linha": labels},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    link = f"{config.typebot_cfg()['viewer']}/{public_id}"
    print(f"✅ Typebot de confirmação criado (ciclo {ciclo})\n🔗 Link: {link}")
    notificar.enviar(f"📋 *Confirmação dos ajustes de hoje ({data}, ciclo {ciclo})*\n\nRevise e confirme:\n{link}")
    return link


def interpretar_confirmacao(mapping_conf, linhas, data, resultado):
    """Pura (testável): resultado do Typebot de confirmação -> dict com 'tipo' confirmar/cancelar/corrigir/None.
    Em 'corrigir': linha_idx, nova_linha (None = remover), novas_linhas_extra e novo_tema."""
    if not resultado:
        return {"tipo": None}
    v = {x["id"]: x.get("value") for x in resultado["variables"]}
    escolha = v.get("var_confirmacao")
    if escolha == "✅ Confirmar e aplicar":
        return {"tipo": "confirmar"}
    if escolha == "❌ Cancelar":
        return {"tipo": "cancelar"}
    if escolha != "✏️ Corrigir alguma linha":
        return {"tipo": None}
    escolhido = v.get("var_linha_escolhida")
    if escolhido not in mapping_conf["labels_linha"]:
        return {"tipo": None}
    i = mapping_conf["labels_linha"].index(escolhido)
    orig = linhas[i]
    grupos_ativos, campanhas = _dados_conta_mapping(data, orig["customer_id"])
    _, lookup_destino = apoio.opcoes_destino(grupos_ativos)
    camp_por_nome = {c["nome"]: c["id"] for c in campanhas}
    acao = v.get(f"var_corr{i}_acao")
    nova, extras, tema = None, [], None
    cab = (orig["conta"], orig["customer_id"], orig["termo"])

    if acao == ACAO_TEMA:
        tema = {"conta": orig["conta"], "customer_id": orig["customer_id"], "termo": orig["termo"], "data": data}
    elif acao == ACAO_POSITIVAR:
        novas = apoio.linhas_positivar(*cab, _split_destinos(v.get(f"var_corr{i}_destino"), lookup_destino.keys()), lookup_destino)
        nova, extras = (novas[0], novas[1:]) if novas else (None, [])
    elif acao == ACAO_PAUSAR:
        op = dict(_termo_mapping(data, orig["customer_id"], orig["termo"]).get("pausar_opcoes") or {})
        novas = apoio.linhas_pausar(*cab, _split_destinos(v.get(f"var_corr{i}_pausar"), op.keys()), op)
        nova, extras = (novas[0], novas[1:]) if novas else (None, [])
    elif acao == ACAO_NEGATIVAR and v.get(f"var_corr{i}_escopo") == ESCOPO_GRUPO:
        novas = apoio.linhas_positivar(*cab, _split_destinos(v.get(f"var_corr{i}_neggrupo"), lookup_destino.keys()),
                                       lookup_destino, acao="negativar_grupo")
        nova, extras = (novas[0], novas[1:]) if novas else (None, [])
    elif acao == ACAO_NEGATIVAR:
        if v.get(f"var_corr{i}_escopo") == ESCOPO_ESCOLHER:
            onde = v.get(f"var_corr{i}_campanha", "?")
            ids = [camp_por_nome[onde]] if onde in camp_por_nome else []
        else:
            onde, ids = ESCOPO_TODAS, [c["id"] for c in campanhas]
        nova = {"conta": orig["conta"], "customer_id": orig["customer_id"], "acao": "negativar",
                "termo": orig["termo"], "onde": onde, "campaign_ids": ids}
    # Ignorar / sem resposta: nova fica None => a linha é removida
    return {"tipo": "corrigir", "linha_idx": i, "nova_linha": nova, "novas_linhas_extra": extras, "novo_tema": tema}


def ler_confirmacao(data):
    mapping_conf = _carregar(config.CONFIRMACAO_TPL, data)
    resultado = _resultado_mais_recente(mapping_conf["typebot_id"])
    if not resultado:
        return {"tipo": None}
    return interpretar_confirmacao(mapping_conf, _carregar(config.RESPOSTAS_TPL, data), data, resultado)
