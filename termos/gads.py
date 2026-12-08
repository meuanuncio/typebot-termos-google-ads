# -*- coding: utf-8 -*-
"""Acesso ao Google Ads (API oficial, credenciais próprias via .env)."""
import os
import re

from . import config

MATCH_TYPE_MAP = {"exact": "EXACT", "phrase": "PHRASE", "broad": "BROAD"}
KEYWORD_MAX_CHARS = 80
KEYWORD_MAX_WORDS = 10


def get_client():
    from google.ads.googleads.client import GoogleAdsClient

    cfg = {
        "developer_token": config.exigir("GOOGLE_ADS_DEVELOPER_TOKEN"),
        "client_id": config.exigir("GOOGLE_ADS_CLIENT_ID"),
        "client_secret": config.exigir("GOOGLE_ADS_CLIENT_SECRET"),
        "refresh_token": config.exigir("GOOGLE_ADS_REFRESH_TOKEN"),
        "use_proto_plus": True,
    }
    login = config.so_digitos(os.getenv("GOOGLE_ADS_LOGIN_CUSTOMER_ID", ""))
    if login:  # só necessário quando se acessa as contas através de uma MCC
        cfg["login_customer_id"] = login
    return GoogleAdsClient.load_from_dict(cfg)


def validar_keyword(palavra):
    """None se válida; mensagem de erro se passar dos limites do Google Ads (80 caracteres / 10 palavras)."""
    if len(palavra) > KEYWORD_MAX_CHARS:
        return f"Keyword com {len(palavra)} caracteres, limite é {KEYWORD_MAX_CHARS}: '{palavra}'"
    n = len(palavra.split())
    if n > KEYWORD_MAX_WORDS:
        return f"Keyword com {n} palavras, limite é {KEYWORD_MAX_WORDS}: '{palavra}'"
    return None


# ── leitura ──────────────────────────────────────────────────────────────────

def buscar_termos(customer_id, since, until, limite=500):
    """Termos de pesquisa do período. Cada item: termo, status (NONE = ainda não é palavra nem negativa),
    campanha, grupo, impressoes, cliques, gasto (R$), conversoes. Em caso de erro devolve [{'erro': ...}]."""
    try:
        ga = get_client().get_service("GoogleAdsService")
        query = f"""
            SELECT search_term_view.search_term, search_term_view.status,
                   ad_group.name, campaign.name,
                   metrics.impressions, metrics.clicks, metrics.cost_micros, metrics.conversions
            FROM search_term_view
            WHERE segments.date BETWEEN '{since}' AND '{until}'
              AND metrics.impressions > 0
            ORDER BY metrics.impressions DESC
            LIMIT {int(limite)}
        """
        out = []
        for row in ga.search(customer_id=customer_id, query=query):
            out.append({
                "termo": row.search_term_view.search_term,
                "status": row.search_term_view.status.name,
                "grupo": row.ad_group.name,
                "campanha": row.campaign.name,
                "impressoes": row.metrics.impressions,
                "cliques": row.metrics.clicks,
                "gasto": row.metrics.cost_micros / 1_000_000,
                "conversoes": int(row.metrics.conversions),
            })
        return out
    except Exception as e:  # noqa: BLE001 - qualquer falha vira "sem dados", nunca derruba o fluxo
        return [{"erro": str(e)}]


def listar_grupos(customer_id):
    """Grupos de anúncios ativos (em campanhas ativas e veiculando)."""
    ga = get_client().get_service("GoogleAdsService")
    query = """
        SELECT campaign.id, campaign.name, ad_group.id, ad_group.name, ad_group.type
        FROM ad_group
        WHERE ad_group.status = 'ENABLED'
          AND campaign.status = 'ENABLED'
          AND campaign.serving_status = 'SERVING'
        ORDER BY campaign.name, ad_group.name
    """
    return [{
        "campaign_id": str(r.campaign.id), "campaign_name": r.campaign.name,
        "adgroup_id": str(r.ad_group.id), "adgroup_name": r.ad_group.name,
        "adgroup_type": r.ad_group.type_.name,
    } for r in ga.search(customer_id=customer_id, query=query)]


def listar_palavras_ativas(customer_id):
    """Palavras-chave positivas (ENABLED/PAUSED) de campanhas e grupos ativos."""
    ga = get_client().get_service("GoogleAdsService")
    query = """SELECT campaign.id, campaign.name, ad_group.id, ad_group.name,
                      ad_group_criterion.criterion_id, ad_group_criterion.keyword.text,
                      ad_group_criterion.keyword.match_type, ad_group_criterion.status,
                      ad_group_criterion.negative
               FROM ad_group_criterion
               WHERE ad_group_criterion.type = KEYWORD AND campaign.status = ENABLED
                 AND ad_group.status = ENABLED AND ad_group_criterion.status != REMOVED"""
    out = []
    for r in ga.search(customer_id=customer_id, query=query):
        if r.ad_group_criterion.negative:
            continue
        out.append({
            "texto": r.ad_group_criterion.keyword.text,
            "campaign_id": str(r.campaign.id), "campaign_name": r.campaign.name,
            "adgroup_id": str(r.ad_group.id), "adgroup_name": r.ad_group.name,
            "match": r.ad_group_criterion.keyword.match_type.name,
            "status": r.ad_group_criterion.status.name,
            "criterion_id": str(r.ad_group_criterion.criterion_id),
        })
    return out


# ── escrita (só chamadas depois da confirmação no Typebot) ───────────────────

def positiva(customer_id, adgroup_id, palavra, correspondencia="phrase"):
    erro = validar_keyword(palavra)
    if erro:
        return {"erro": erro, "palavra": palavra}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "palavra": palavra}
    client = get_client()
    svc = client.get_service("AdGroupCriterionService")
    op = client.get_type("AdGroupCriterionOperation")
    crit = op.create
    crit.ad_group = client.get_service("AdGroupService").ad_group_path(customer_id, adgroup_id)
    crit.status = client.enums.AdGroupCriterionStatusEnum["ENABLED"]
    crit.keyword.text = palavra
    crit.keyword.match_type = client.enums.KeywordMatchTypeEnum[MATCH_TYPE_MAP.get(correspondencia, "PHRASE")]
    try:
        svc.mutate_ad_group_criteria(customer_id=customer_id, operations=[op])
        return {"ok": True, "palavra": palavra}
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        # políticas "exemptíveis" (ex.: saúde): só se o time optar por isso (ISENTAR_POLITICAS=true)
        if config.ISENTAR_POLITICAS and "is_exemptible: true" in msg:
            nomes = re.findall(r'policy_name: "([^"]+)"', msg)
            textos = re.findall(r'violating_text: "([^"]+)"', msg)
            if nomes:
                try:
                    for nome, texto in zip(nomes, textos):
                        pvk = client.get_type("PolicyViolationKey")
                        pvk.policy_name, pvk.violating_text = nome, texto
                        op.exempt_policy_violation_keys.append(pvk)
                    svc.mutate_ad_group_criteria(customer_id=customer_id, operations=[op])
                    return {"ok": True, "isento": True, "palavra": palavra}
                except Exception as e2:  # noqa: BLE001
                    return {"erro": str(e2), "palavra": palavra}
        return {"erro": msg, "palavra": palavra}


def negativa_campanha(customer_id, campaign_id, palavra, correspondencia="phrase"):
    erro = validar_keyword(palavra)
    if erro:
        return {"erro": erro, "palavra": palavra}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "palavra": palavra}
    try:
        client = get_client()
        svc = client.get_service("CampaignCriterionService")
        op = client.get_type("CampaignCriterionOperation")
        crit = op.create
        crit.campaign = client.get_service("CampaignService").campaign_path(customer_id, campaign_id)
        crit.negative = True
        crit.keyword.text = palavra
        crit.keyword.match_type = client.enums.KeywordMatchTypeEnum[MATCH_TYPE_MAP.get(correspondencia, "PHRASE")]
        svc.mutate_campaign_criteria(customer_id=customer_id, operations=[op])
        return {"ok": True, "palavra": palavra}
    except Exception as e:  # noqa: BLE001
        return {"erro": str(e), "palavra": palavra}


def negativa_grupo(customer_id, adgroup_id, palavra, correspondencia="phrase"):
    erro = validar_keyword(palavra)
    if erro:
        return {"erro": erro, "palavra": palavra}
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "palavra": palavra}
    try:
        client = get_client()
        svc = client.get_service("AdGroupCriterionService")
        op = client.get_type("AdGroupCriterionOperation")
        crit = op.create
        crit.ad_group = client.get_service("AdGroupService").ad_group_path(customer_id, adgroup_id)
        crit.negative = True
        crit.keyword.text = palavra
        crit.keyword.match_type = client.enums.KeywordMatchTypeEnum[MATCH_TYPE_MAP.get(correspondencia, "PHRASE")]
        svc.mutate_ad_group_criteria(customer_id=customer_id, operations=[op])
        return {"ok": True, "palavra": palavra}
    except Exception as e:  # noqa: BLE001
        return {"erro": str(e), "palavra": palavra}


def pausar_palavra(customer_id, adgroup_id, criterion_id):
    """Pausa (PAUSED) uma palavra existente. Reversível."""
    if config.DRY_RUN:
        return {"ok": True, "dry_run": True, "palavra": str(criterion_id)}
    try:
        from google.api_core import protobuf_helpers

        client = get_client()
        svc = client.get_service("AdGroupCriterionService")
        op = client.get_type("AdGroupCriterionOperation")
        crit = op.update
        crit.resource_name = svc.ad_group_criterion_path(customer_id, adgroup_id, criterion_id)
        crit.status = client.enums.AdGroupCriterionStatusEnum["PAUSED"]
        client.copy_from(op.update_mask, protobuf_helpers.field_mask(None, crit._pb))
        svc.mutate_ad_group_criteria(customer_id=customer_id, operations=[op])
        return {"ok": True, "palavra": str(criterion_id)}
    except Exception as e:  # noqa: BLE001
        return {"erro": str(e), "palavra": str(criterion_id)}
