# -*- coding: utf-8 -*-
"""Teste offline: Google Ads e Typebot simulados (nenhuma chamada de rede, nenhuma conta real)."""
import json

import pytest

from termos import apoio, aplicar, config, gads, notificar, orquestrador
from termos import typebot_flow as tf

DATA = "2030-01-15"
CONTA = {"nome": "Conta Teste", "customer_id": "1112223334"}

GRUPOS = [
    {"campaign_id": "1", "campaign_name": "Camp A", "adgroup_id": "11", "adgroup_name": "Curso, Online", "adgroup_type": "SEARCH_STANDARD"},
    {"campaign_id": "2", "campaign_name": "Camp B", "adgroup_id": "21", "adgroup_name": "Curso, Online", "adgroup_type": "SEARCH_STANDARD"},
    {"campaign_id": "2", "campaign_name": "Camp B", "adgroup_id": "22", "adgroup_name": "Marca", "adgroup_type": "SEARCH_STANDARD"},
    {"campaign_id": "3", "campaign_name": "Shopping", "adgroup_id": "31", "adgroup_name": "Prod", "adgroup_type": "SHOPPING_PRODUCT_ADS"},
]
TERMOS = [
    {"termo": "curso de oratoria online", "status": "NONE", "grupo": "Marca", "campanha": "Camp B",
     "impressoes": 100, "cliques": 10, "gasto": 25.5, "conversoes": 2},
    {"termo": "como falar em publico", "status": "NONE", "grupo": "Marca", "campanha": "Camp B",
     "impressoes": 50, "cliques": 0, "gasto": 0, "conversoes": 0},
    {"termo": "ja positivado", "status": "ADDED", "grupo": "Marca", "campanha": "Camp B",
     "impressoes": 500, "cliques": 50, "gasto": 90, "conversoes": 9},
    {"termo": "grátis", "status": "NONE", "grupo": "Marca", "campanha": "Camp B",
     "impressoes": 5, "cliques": 1, "gasto": 1, "conversoes": 0},
]
PALAVRAS = [{"texto": "Como Falar em Público", "campaign_id": "2", "campaign_name": "Camp B", "adgroup_id": "22",
             "adgroup_name": "Marca", "match": "PHRASE", "status": "ENABLED", "criterion_id": "777"}]


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ESTADO_DIR", tmp_path / "estado")
    monkeypatch.setattr(config, "REGRAS_GRUPO_JSON", tmp_path / "regras.json")
    (tmp_path / "regras.json").write_text(json.dumps({"*": [{"padrao": "oratoria", "grupo": "Curso, Online"}]}))
    monkeypatch.setenv("TYPEBOT_API_TOKEN", "x")
    monkeypatch.setenv("TYPEBOT_WORKSPACE_ID", "ws")
    monkeypatch.setenv("TYPEBOT_BUILDER_URL", "https://builder.exemplo")
    monkeypatch.setenv("TYPEBOT_VIEWER_URL", "https://viewer.exemplo")
    monkeypatch.setenv("NOTIFY_PROVIDER", "console")
    monkeypatch.setattr(gads, "buscar_termos", lambda cid, since, until, limite=500: [dict(t) for t in TERMOS])
    monkeypatch.setattr(gads, "listar_grupos", lambda cid: [dict(g) for g in GRUPOS])
    monkeypatch.setattr(gads, "listar_palavras_ativas", lambda cid: [dict(p) for p in PALAVRAS])
    apoio._cache_existentes.clear()


class TypebotFalso:
    """Imita a API do Typebot o suficiente para o fluxo: cria, grava, publica e devolve resultados."""

    def __init__(self, monkeypatch):
        self.bots, self.resultados, self.n = {}, {}, 0
        monkeypatch.setattr(tf.requests, "post", self.post)
        monkeypatch.setattr(tf.requests, "patch", self.patch)
        monkeypatch.setattr(tf.requests, "get", self.get)

    class R:
        def __init__(self, dados, status=200):
            self._d, self.status_code, self.text = dados, status, json.dumps(dados)

        def json(self):
            return self._d

        def raise_for_status(self):
            assert self.status_code < 400

    def post(self, url, headers=None, json=None, timeout=None):
        if url.endswith("/typebots"):
            self.n += 1
            tid = f"tb{self.n}"
            self.bots[tid] = {"name": json["typebot"]["name"]}
            return self.R({"typebot": {"id": tid}})
        return self.R({})  # publish

    def patch(self, url, headers=None, json=None, timeout=None):
        tid = url.rsplit("/", 1)[1]
        self.bots[tid].update(json["typebot"])
        return self.R({})

    def get(self, url, headers=None, timeout=None):
        tid = url.split("/typebots/")[1].split("/")[0]
        return self.R({"results": self.resultados.get(tid, [])})

    def responder(self, tid, respostas, completo=True):
        """respostas: {nome_da_variavel: valor}"""
        bot = self.bots[tid]
        por_nome = {v["name"]: v["id"] for v in bot["variables"]}
        variaveis = [{"id": por_nome[n], "name": n, "value": v} for n, v in respostas.items()]
        self.resultados[tid] = [{"createdAt": "2030-01-16T10:00:00Z", "isCompleted": completo, "variables": variaveis}]


def validar_grafo(bot):
    """Toda aresta aponta para um group existente; todo outgoingEdgeId aponta para uma aresta existente;
    nenhum bloco/ítem de saída ficou solto (exceto os do group final)."""
    grupos = {g["id"]: g for g in bot["groups"]}
    arestas = {e["id"]: e for e in bot["edges"]}
    assert len(arestas) == len(bot["edges"]), "ids de aresta duplicados"
    assert len({g["id"] for g in bot["groups"]}) == len(bot["groups"]), "ids de group duplicados"
    ids_blocos = [b["id"] for g in bot["groups"] for b in g["blocks"]]
    assert len(ids_blocos) == len(set(ids_blocos)), "ids de bloco duplicados"
    for e in bot["edges"]:
        assert e["to"]["groupId"] in grupos, f"aresta {e['id']} para group inexistente"
    for g in bot["groups"]:
        for b in g["blocks"]:
            if b.get("outgoingEdgeId"):
                assert b["outgoingEdgeId"] in arestas
            for it in b.get("items", []):
                if it.get("outgoingEdgeId"):
                    assert it["outgoingEdgeId"] in arestas
    variaveis = {v["id"] for v in bot["variables"]}
    assert len(variaveis) == len(bot["variables"]), "ids de variável duplicados"
    for g in bot["groups"]:
        for b in g["blocks"]:
            if b["type"] == "choice input":
                assert b["options"]["variableId"] in variaveis
    # ninguém fica sem saída: choice de seleção única precisa de saída em TODOS os itens; multi, no bloco
    for g in bot["groups"]:
        if g["id"] in ("g_fim", "g_fim_ok", "g_fim_cancel", "g_fim_corr"):
            continue
        for b in g["blocks"]:
            if b["type"] != "choice input":
                continue
            if b["options"].get("isMultipleChoice"):
                assert b.get("outgoingEdgeId"), f"multi-seleção sem saída: {b['id']}"
            else:
                for it in b["items"]:
                    assert it.get("outgoingEdgeId"), f"item sem saída: {b['id']}/{it['content']}"


def test_fluxo_completo(monkeypatch, capsys):
    tb = TypebotFalso(monkeypatch)
    contas = [CONTA]
    link = tf.gerar(DATA, contas)
    assert link == f"https://viewer.exemplo/termos-{DATA}"
    bot = tb.bots["tb1"]
    validar_grafo(bot)

    mapping = json.loads(config.caminho_estado(config.MAPPING_TPL, DATA).read_text(encoding="utf-8"))
    termos = mapping["contas"][0]["termos"]
    # só candidatos (status NONE), ordenados por conversão/gasto; "já positivado" fica de fora
    assert [t["termo"] for t in termos] == ["curso de oratoria online", "grátis", "como falar em publico"]
    # termo que já é palavra ativa ganha o botão Pausar; os outros não
    assert termos[2]["var_pausar"] and not termos[0]["var_pausar"] and not termos[1]["var_pausar"]
    # grupo Shopping não aceita palavra: não vira opção de destino
    textos_itens = [it["content"] for g in bot["groups"] for b in g["blocks"] if b["type"] == "choice input" for it in b["items"]]
    destinos = [it["content"] for g in bot["groups"] for b in g["blocks"]
                if b["type"] == "choice input" and b["id"].endswith(("_pos_choice", "_neggrp_choice"))
                for it in b["items"]]
    assert destinos and not any("Shopping" in t for t in destinos)
    assert "🌐 Todas as campanhas / Curso, Online" in textos_itens
    # sugestão por regra e aviso de duplicata aparecem no texto
    textos = json.dumps(bot["groups"], ensure_ascii=False)
    assert "Sugestão de grupo: Curso, Online" in textos and "Já existe como palavra em" in textos

    # decisões: positivar no atalho (nome de grupo com vírgula!) + negativar em campanha + pausar
    v = {t["var_acao"]: t for t in termos}
    nome = {x["id"]: x["name"] for x in bot["variables"]}
    tb.responder("tb1", {
        nome[termos[0]["var_acao"]]: "Positivar",
        nome[termos[0]["var_destino"]]: "🌐 Todas as campanhas / Curso, Online, Camp B / Marca",
        nome[termos[2]["var_acao"]]: "⏸️ Pausar palavra",
        nome[termos[2]["var_pausar"]]: "Camp B / Marca [frase]",
        nome[termos[1]["var_acao"]]: "Negativar",
        nome[termos[1]["var_escopo"]]: "Escolher campanha",
        nome[termos[1]["var_campanha"]]: "Camp A",
    })
    linhas, temas = tf.montar_linhas(mapping, tf._resultado_mais_recente("tb1"))
    assert temas == []
    acoes = [(l["acao"], l["termo"]) for l in linhas]
    assert ("positivar", "curso de oratoria online") in acoes
    pos = [l for l in linhas if l["acao"] == "positivar"]
    assert any(l.get("adgroup_ids") == ["11", "21"] for l in pos), "atalho deve cobrir as 2 campanhas"
    assert any(l["adgroup_id"] == "22" for l in pos), "grupo individual (Camp B / Marca) mantido"
    neg = next(l for l in linhas if l["acao"] == "negativar")
    assert neg["campaign_ids"] == ["1"]
    paus = next(l for l in linhas if l["acao"] == "pausar")
    assert paus["criterios"] == [{"adgroup_id": "22", "criterion_id": "777"}]

    # confirmação
    config.caminho_estado(config.RESPOSTAS_TPL, DATA).write_text(json.dumps(linhas), encoding="utf-8")
    tf.gerar_confirmacao(DATA)
    validar_grafo(tb.bots["tb2"])
    conf = json.loads(config.caminho_estado(config.CONFIRMACAO_TPL, DATA).read_text(encoding="utf-8"))
    nome2 = {x["id"]: x["name"] for x in tb.bots["tb2"]["variables"]}
    tb.responder("tb2", {"confirmacao": "✅ Confirmar e aplicar"})
    assert tf.ler_confirmacao(DATA) == {"tipo": "confirmar"}

    # correção da linha do negativar -> "Todas as campanhas ativas"
    idx = [i for i, l in enumerate(linhas) if l["acao"] == "negativar"][0]
    tb.responder("tb2", {"confirmacao": "✏️ Corrigir alguma linha", "linha_escolhida": conf["labels_linha"][idx],
                         f"corr{idx}_acao": "Negativar", f"corr{idx}_escopo": "Todas as campanhas ativas"})
    r = tf.ler_confirmacao(DATA)
    assert r["tipo"] == "corrigir" and r["linha_idx"] == idx
    assert r["nova_linha"]["campaign_ids"] == ["1", "2", "3"]
    # corrigir para Ignorar remove a linha
    tb.responder("tb2", {"confirmacao": "✏️ Corrigir alguma linha", "linha_escolhida": conf["labels_linha"][idx],
                         f"corr{idx}_acao": "Ignorar"})
    assert tf.ler_confirmacao(DATA)["nova_linha"] is None


def test_aplicar_chama_api_certa(monkeypatch):
    chamadas = []
    monkeypatch.setattr(gads, "positiva", lambda c, g, p, m: chamadas.append(("pos", g, p, m)) or {"ok": True, "palavra": p})
    monkeypatch.setattr(gads, "negativa_campanha", lambda c, g, p, m: chamadas.append(("negc", g, p, m)) or {"ok": True, "palavra": p})
    monkeypatch.setattr(gads, "negativa_grupo", lambda c, g, p, m: chamadas.append(("negg", g, p, m)) or {"ok": True, "palavra": p})
    monkeypatch.setattr(gads, "pausar_palavra", lambda c, g, k: chamadas.append(("paus", g, k)) or {"ok": True, "palavra": k})
    linhas = [
        {"conta": "T", "customer_id": "1", "acao": "positivar", "termo": "novo termo", "onde": "x", "adgroup_id": "11", "adgroup_ids": ["11", "21"]},
        {"conta": "T", "customer_id": "1", "acao": "positivar", "termo": "como falar em publico", "onde": "Camp B / Marca", "adgroup_id": "22"},
        {"conta": "T", "customer_id": "1", "acao": "negativar", "termo": "gratis", "onde": "t", "campaign_ids": ["1", "2"]},
        {"conta": "T", "customer_id": "1", "acao": "negativar_grupo", "termo": "x", "onde": "t", "adgroup_id": "22"},
        {"conta": "T", "customer_id": "1", "acao": "pausar", "termo": "y", "onde": "t", "criterios": [{"adgroup_id": "22", "criterion_id": "777"}]},
    ]
    erros = aplicar.aplicar_linhas(linhas, data=DATA)
    assert ("pos", "11", "novo termo", "phrase") in chamadas and ("pos", "21", "novo termo", "phrase") in chamadas
    # "como falar em publico" já existe na Camp B (mesma campanha do grupo 22): trava de duplicata
    assert not any(c[:3] == ("pos", "22", "como falar em publico") for c in chamadas)
    assert len(erros) == 1 and "não duplicado" in erros[0]
    assert [c[:2] for c in chamadas if c[0] == "negc"] == [("negc", "1"), ("negc", "2")]
    hist = (config.ESTADO_DIR / "historico_ajustes.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(hist) == 4  # a linha com duplicata não entra no histórico


def test_orquestrador_estados(monkeypatch):
    tb = TypebotFalso(monkeypatch)
    monkeypatch.setattr(config, "carregar_contas", lambda: [CONTA])
    monkeypatch.setattr(config, "HORA_INICIO", "00:00")
    orquestrador.tick(DATA)  # gera o Typebot 1
    assert config.caminho_estado(config.MAPPING_TPL, DATA).exists()
    orquestrador.tick(DATA)  # ainda sem resposta: não faz nada
    assert not config.caminho_estado(config.RESPOSTAS_TPL, DATA).exists()
    mapping = json.loads(config.caminho_estado(config.MAPPING_TPL, DATA).read_text(encoding="utf-8"))
    nome = {x["id"]: x["name"] for x in tb.bots["tb1"]["variables"]}
    t0 = mapping["contas"][0]["termos"][0]
    tb.responder("tb1", {nome[t["var_acao"]]: "Ignorar" for t in mapping["contas"][0]["termos"]}
                 | {nome[t0["var_acao"]]: "💡 Tema conteúdo"})
    orquestrador.tick(DATA)  # tudo ignorado/tema: encerra sem ações
    assert json.loads(config.caminho_estado(config.APLICADO_TPL, DATA).read_text(encoding="utf-8"))["status"] == "sem_acoes"
    assert (config.ESTADO_DIR / "temas_conteudo.jsonl").exists()


def test_sem_termos_marca_dia_concluido(monkeypatch):
    monkeypatch.setattr(config, "carregar_contas", lambda: [CONTA])
    monkeypatch.setattr(config, "HORA_INICIO", "00:00")
    monkeypatch.setattr(gads, "buscar_termos", lambda *a, **k: [])
    orquestrador.tick(DATA)
    assert json.loads(config.caminho_estado(config.APLICADO_TPL, DATA).read_text(encoding="utf-8"))["status"] == "sem_termos"


def test_notificacao_provedores(monkeypatch):
    enviados = []

    class R:
        def raise_for_status(self):
            pass

    monkeypatch.setattr(notificar.requests, "post", lambda url, **kw: enviados.append((url, kw)) or R())
    monkeypatch.setenv("NOTIFY_TO", "5500000000001,5500000000002")
    monkeypatch.setenv("NOTIFY_PROVIDER", "evolution")
    monkeypatch.setenv("EVOLUTION_URL", "https://evo.exemplo/")
    monkeypatch.setenv("EVOLUTION_INSTANCE", "inst")
    monkeypatch.setenv("EVOLUTION_API_KEY", "k")
    assert notificar.enviar("oi")
    assert enviados[0][0] == "https://evo.exemplo/message/sendText/inst" and len(enviados) == 2
    monkeypatch.setenv("NOTIFY_PROVIDER", "webhook")
    monkeypatch.setenv("NOTIFY_WEBHOOK_URL", "https://hook.exemplo/x")
    assert notificar.enviar("oi") and enviados[-1][1]["json"] == {"to": "5500000000002", "text": "oi"}
    # provedor quebrado não derruba o fluxo
    monkeypatch.setattr(notificar.requests, "post", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("fora do ar")))
    assert notificar.enviar("oi") is False


def test_split_destinos_com_virgula_no_nome():
    labels = ["Camp / Ombro, Quadril e Joelho", "Camp / Marca"]
    assert tf._split_destinos("Camp / Ombro, Quadril e Joelho, Camp / Marca", labels) == labels
