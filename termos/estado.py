# -*- coding: utf-8 -*-
"""Estado simples em arquivos .jsonl dentro de ESTADO_DIR (sem planilha, sem banco)."""
import json

from . import config


def _anexar(nome, registros):
    if not registros:
        return
    config.ESTADO_DIR.mkdir(parents=True, exist_ok=True)
    with open(config.ESTADO_DIR / nome, "a", encoding="utf-8") as f:
        for r in registros:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def salvar_temas_conteudo(temas):
    """Termos marcados como '💡 Tema conteúdo' (ideias de pauta para o time de conteúdo)."""
    _anexar("temas_conteudo.jsonl", temas)


def registrar_historico_ajustes(data, linhas):
    """Histórico das ações aplicadas com sucesso (auditoria do que foi positivado/negativado/pausado)."""
    _anexar("historico_ajustes.jsonl", [
        {"data": data, "conta": l["conta"], "customer_id": l["customer_id"],
         "acao": l["acao"], "termo": l["termo"], "onde": l["onde"]} for l in linhas])
