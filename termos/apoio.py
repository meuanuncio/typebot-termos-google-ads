# -*- coding: utf-8 -*-
"""Lógica de apoio ao fluxo (sem chamadas externas, exceto onde indicado):
botões de destino, linhas de ação, avisos de duplicata e sugestão de grupo por regras."""
import json
import re
import unicodedata

from . import config, gads

ATALHO_PREFIXO = "🌐 Todas as campanhas / "
ATALHO_PAUSAR = "🌐 Todas as ocorrências"
_MATCH_PT = {"PHRASE": "frase", "EXACT": "exata", "BROAD": "ampla"}


def norm(s):
    s = unicodedata.normalize("NFD", (s or "").lower())
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9 ]", "", s).strip()


# ── destinos do "Positivar" / negativa de grupo ──────────────────────────────

def opcoes_destino(grupos_ativos):
    """(labels na ordem dos botões, lookup label -> [grupos]).
    Atalho 'Todas as campanhas / <grupo>' só existe para nomes de grupo presentes em 2+ campanhas."""
    # só grupos de pesquisa aceitam palavra-chave (Shopping/Display/etc. não)
    grupos_ativos = [g for g in grupos_ativos if str(g.get("adgroup_type") or "SEARCH").startswith("SEARCH")]
    por_nome = {}
    for g in grupos_ativos:
        por_nome.setdefault(g["adgroup_name"], []).append(g)
    labels, lookup = [], {}
    for nome, gs in por_nome.items():
        if len(gs) >= 2:
            label = f"{ATALHO_PREFIXO}{nome}"
            labels.append(label)
            lookup[label] = gs
    for g in grupos_ativos:
        label = f"{g['campaign_name']} / {g['adgroup_name']}"
        labels.append(label)
        lookup[label] = [g]
    return labels, lookup


def linhas_positivar(conta, customer_id, termo, destinos_label, lookup, acao="positivar"):
    """Linhas de ação a partir dos rótulos escolhidos. Um atalho vira UMA linha com adgroup_ids;
    grupo individual já coberto por um atalho é descartado."""
    linhas, cobertos = [], set()
    for label in destinos_label:
        gs = lookup.get(label)
        if gs and label.startswith(ATALHO_PREFIXO):
            ids = [g["adgroup_id"] for g in gs]
            cobertos.update(ids)
            linhas.append({"conta": conta, "customer_id": customer_id, "acao": acao, "termo": termo,
                           "onde": f"Todas as campanhas ({len(gs)}) / {gs[0]['adgroup_name']}",
                           "adgroup_id": ids[0], "adgroup_ids": ids})
    for label in destinos_label:
        if label.startswith(ATALHO_PREFIXO):
            continue
        gs = lookup.get(label)
        g = gs[0] if gs else None
        if g and g["adgroup_id"] in cobertos:
            continue
        linhas.append({"conta": conta, "customer_id": customer_id, "acao": acao, "termo": termo,
                       "onde": label, "adgroup_id": g["adgroup_id"] if g else None})
    return linhas


# ── palavras já existentes ───────────────────────────────────────────────────

_cache_existentes = {}


def palavras_existentes(customer_id, fresco=False):
    """{texto normalizado: [hits]}. Falha de API vira dict vazio ("sem informação"), nunca quebra."""
    if fresco:
        _cache_existentes.pop(customer_id, None)
    if customer_id in _cache_existentes:
        return _cache_existentes[customer_id]
    out = {}
    try:
        for h in gads.listar_palavras_ativas(customer_id):
            out.setdefault(norm(h["texto"]), []).append(h)
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  palavras_existentes({customer_id}) falhou: {e}")
        out = {}
    _cache_existentes[customer_id] = out
    return out


def aviso_duplicata(existentes, termo):
    hits = existentes.get(norm(termo)) or []
    if not hits:
        return ""
    por_grupo = {}
    for h in hits:
        d = por_grupo.setdefault(h["adgroup_name"], {"camps": set(), "match": set(), "ativa": False})
        d["camps"].add(h["campaign_id"])
        d["match"].add(_MATCH_PT.get(h["match"], h["match"]))
        d["ativa"] |= h["status"] == "ENABLED"
    partes = []
    for g, d in list(por_grupo.items())[:3]:
        est = "" if d["ativa"] else ", pausada"
        partes.append(f"{g} ({'/'.join(sorted(d['match']))}{est}, {len(d['camps'])} camp.)")
    return "⚠️ Já existe como palavra em: " + "; ".join(partes)


def checar_duplicata_aplicacao(customer_id, adgroup_id, termo):
    """Descreve onde a palavra já existe na MESMA campanha do grupo de destino, ou None se pode aplicar."""
    if not config.BLOQUEAR_DUPLICATA:
        return None
    try:
        camp_do_grupo = {g["adgroup_id"]: g["campaign_id"] for g in gads.listar_grupos(customer_id)}
        camp = camp_do_grupo.get(str(adgroup_id))
        if not camp:
            return None
        for h in palavras_existentes(customer_id, fresco=True).get(norm(termo), []):
            if h["campaign_id"] == camp:
                return f"{h['campaign_name']} / {h['adgroup_name']} ({h['match']}, {h['status']})"
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  checar_duplicata_aplicacao falhou, aplicando sem a trava: {e}")
    return None


# ── sugestão de grupo por regras (opcional) ──────────────────────────────────

def sugerir_grupo(customer_id, termo):
    """Lê regras_grupo.json (opcional):
        {"*": [{"padrao": "regex sobre o termo sem acento", "grupo": "nome do grupo"}],
         "1234567890": [ ...regras só dessa conta... ]}
    Devolve o nome do grupo da primeira regra que casar, ou None."""
    if not config.REGRAS_GRUPO_JSON.exists():
        return None
    try:
        regras = json.loads(config.REGRAS_GRUPO_JSON.read_text(encoding="utf-8"))
        t = norm(termo)
        for r in regras.get(str(customer_id), []) + regras.get("*", []):
            if re.search(r["padrao"], t):
                return r["grupo"]
    except Exception as e:  # noqa: BLE001
        print(f"⚠️  regras_grupo.json inválido, ignorando: {e}")
    return None


# ── pausar palavra ───────────────────────────────────────────────────────────

def opcoes_pausar(existentes, termo):
    """Palavras ATIVAS iguais ao termo. (labels, lookup). Vazio => o botão 'Pausar palavra' nem aparece."""
    hits = [h for h in (existentes.get(norm(termo)) or []) if h["status"] == "ENABLED"]
    if not hits:
        return [], {}
    labels, lookup = [], {}
    if len(hits) >= 2:
        label = f"{ATALHO_PAUSAR} ({len(hits)})"
        labels.append(label)
        lookup[label] = hits
    for h in hits:
        label = f"{h['campaign_name']} / {h['adgroup_name']} [{_MATCH_PT.get(h['match'], h['match'])}]"
        labels.append(label)
        lookup[label] = [h]
    return labels, lookup


def linhas_pausar(conta, customer_id, termo, escolhidos, lookup):
    linhas, cobertos = [], set()
    for label in escolhidos:
        if label.startswith(ATALHO_PAUSAR) and lookup.get(label):
            hs = lookup[label]
            cobertos.update(h["criterion_id"] for h in hs)
            linhas.append({"conta": conta, "customer_id": customer_id, "acao": "pausar", "termo": termo,
                           "onde": f"Todas as ocorrências ({len(hs)}) de \"{termo}\"",
                           "criterios": [{"adgroup_id": h["adgroup_id"], "criterion_id": h["criterion_id"]} for h in hs]})
    for label in escolhidos:
        if label.startswith(ATALHO_PAUSAR):
            continue
        hs = [h for h in (lookup.get(label) or []) if h["criterion_id"] not in cobertos]
        if hs:
            linhas.append({"conta": conta, "customer_id": customer_id, "acao": "pausar", "termo": termo,
                           "onde": label,
                           "criterios": [{"adgroup_id": h["adgroup_id"], "criterion_id": h["criterion_id"]} for h in hs]})
    return linhas
