# -*- coding: utf-8 -*-
"""Aplica no Google Ads as ações já confirmadas no Typebot (respostas_{data}.json)."""
import json

from . import apoio, config, estado, gads


def _log(conta, tipo, r, destino=""):
    if r.get("ok"):
        extra = " [simulação: DRY_RUN]" if r.get("dry_run") else (" (isenção de política)" if r.get("isento") else "")
        print(f"  ✅ {conta} | {tipo}: '{r.get('palavra', '')}' → {destino}{extra}")
    else:
        print(f"  ❌ {conta} | {tipo} '{r.get('palavra', '')}': {str(r.get('erro', '?'))[:160]}")


def aplicar_linhas(linhas, data=None):
    """Aplica cada linha. Devolve a lista de erros (vazia se tudo certo). Com `data`, grava no histórico
    só as linhas que deram certo por completo."""
    corresp = config.TIPO_CORRESPONDENCIA
    erros, ok_linhas = [], []

    def falha(l, msg):
        print(f"  ❌ {l['conta']} | {msg}")
        erros.append(f"{l['conta']} | {msg}")

    for l in linhas:
        acao = l["acao"]
        if acao == "positivar":
            if not l.get("adgroup_id"):
                falha(l, f"positivar '{l['termo']}': grupo de destino não encontrado ('{l['onde']}')")
                continue
            ids = l.get("adgroup_ids") or [l["adgroup_id"]]  # atalho "Todas as campanhas": um grupo por campanha
            ok, ja_existe = True, []
            for gid in ids:
                ja = apoio.checar_duplicata_aplicacao(l["customer_id"], gid, l["termo"])
                if ja:
                    ja_existe.append(ja)
                    ok = False
                    continue
                r = gads.positiva(l["customer_id"], gid, l["termo"], corresp)
                _log(l["conta"], "positiva", r, l["onde"])
                if not r.get("ok"):
                    ok = False
                    erros.append(f"{l['conta']} | positivar '{l['termo']}' (grupo {gid}): {r.get('erro')}")
            if ja_existe:
                print(f"  ⚠️ {l['conta']} | '{l['termo']}' já existe em {len(ja_existe)} de {len(ids)} campanha(s), não duplicado")
                erros.append(f"{l['conta']} | positivar '{l['termo']}': já existe em {len(ja_existe)} de "
                             f"{len(ids)} campanha(s), não duplicado (ex.: {ja_existe[0]})")
            if ok:
                ok_linhas.append(l)
        elif acao == "negativar_grupo":
            ids = l.get("adgroup_ids") or ([l["adgroup_id"]] if l.get("adgroup_id") else [])
            if not ids:
                falha(l, f"negativar no grupo '{l['termo']}': grupo não encontrado ('{l['onde']}')")
                continue
            ok = True
            for gid in ids:
                r = gads.negativa_grupo(l["customer_id"], gid, l["termo"], corresp)
                _log(l["conta"], "negativa grupo", r, gid)
                if not r.get("ok"):
                    ok = False
                    erros.append(f"{l['conta']} | negativar no grupo '{l['termo']}' ({gid}): {r.get('erro')}")
            if ok:
                ok_linhas.append(l)
        elif acao == "pausar":
            criterios = l.get("criterios") or []
            if not criterios:
                falha(l, f"pausar '{l['termo']}': palavra não encontrada ('{l['onde']}')")
                continue
            ok = True
            for cr in criterios:
                r = gads.pausar_palavra(l["customer_id"], cr["adgroup_id"], cr["criterion_id"])
                _log(l["conta"], "pausa palavra", r, l["onde"])
                if not r.get("ok"):
                    ok = False
                    erros.append(f"{l['conta']} | pausar '{l['termo']}' (grupo {cr['adgroup_id']}): {r.get('erro')}")
            if ok:
                ok_linhas.append(l)
        elif acao == "negativar":
            campanhas = l.get("campaign_ids") or []
            if not campanhas:
                falha(l, f"negativar '{l['termo']}': campanha não encontrada ('{l['onde']}')")
                continue
            ok = True
            for cid in campanhas:
                r = gads.negativa_campanha(l["customer_id"], cid, l["termo"], corresp)
                _log(l["conta"], "negativa campanha", r, cid)
                if not r.get("ok"):
                    ok = False
                    erros.append(f"{l['conta']} | negativar '{l['termo']}' ({cid}): {r.get('erro')}")
            if ok:
                ok_linhas.append(l)

    if data and not config.DRY_RUN:
        estado.registrar_historico_ajustes(data, ok_linhas)
    return erros


def main(data, confirmar=False):
    linhas = json.loads(config.caminho_estado(config.RESPOSTAS_TPL, data).read_text(encoding="utf-8"))
    if not linhas:
        print("Nada para aplicar.")
        return
    from .typebot_flow import imprimir_linhas
    imprimir_linhas(linhas)
    if not confirmar:
        print("\n(modo conferência - rode de novo com --confirmar para aplicar de fato)")
        return
    aplicar_linhas(linhas, data=data)
