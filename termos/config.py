# -*- coding: utf-8 -*-
"""Configuração central: tudo vem de variáveis de ambiente (.env) e de contas.json."""
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

RAIZ = Path(__file__).resolve().parent.parent
ESTADO_DIR = Path(os.getenv("ESTADO_DIR", RAIZ / "estado"))
CONTAS_JSON = Path(os.getenv("CONTAS_JSON", RAIZ / "contas.json"))
REGRAS_GRUPO_JSON = Path(os.getenv("REGRAS_GRUPO_JSON", RAIZ / "regras_grupo.json"))
TIMEZONE = os.getenv("TIMEZONE", "America/Sao_Paulo")

LIMITE_TERMOS_POR_CONTA = int(os.getenv("LIMITE_TERMOS_POR_CONTA", "20"))
TIPO_CORRESPONDENCIA = os.getenv("TIPO_CORRESPONDENCIA", "phrase")  # exact | phrase | broad
BLOQUEAR_DUPLICATA = os.getenv("BLOQUEAR_DUPLICATA", "true").lower() == "true"
ISENTAR_POLITICAS = os.getenv("ISENTAR_POLITICAS", "false").lower() == "true"
# DRY_RUN=true: o fluxo roda inteiro, mas nada é gravado no Google Ads
DRY_RUN = os.getenv("DRY_RUN", "false").lower() == "true"
HORA_INICIO = os.getenv("HORA_INICIO", "08:30")  # não gera o Typebot do dia antes dessa hora

# nomes dos arquivos de estado (ficam em ESTADO_DIR)
MAPPING_TPL = "mapping_{data}.json"
RESPOSTAS_TPL = "respostas_{data}.json"
CONFIRMACAO_TPL = "confirmacao_mapping_{data}.json"
APLICADO_TPL = "aplicado_{data}.json"


def caminho_estado(modelo, data):
    ESTADO_DIR.mkdir(parents=True, exist_ok=True)
    return ESTADO_DIR / modelo.format(data=data)


def agora():
    return datetime.now(ZoneInfo(TIMEZONE))


def data_alvo():
    """O dia analisado é sempre o dia anterior (fuso TIMEZONE)."""
    return (agora() - timedelta(days=1)).strftime("%Y-%m-%d")


def hora_inicio_min():
    h, m = HORA_INICIO.split(":")
    return int(h) * 60 + int(m)


def exigir(nome):
    valor = os.getenv(nome, "").strip()
    if not valor:
        raise RuntimeError(f"Variável de ambiente obrigatória não definida: {nome} (veja .env.example)")
    return valor


def so_digitos(valor):
    return "".join(ch for ch in str(valor) if ch.isdigit())


def carregar_contas():
    """Lê contas.json: [{"nome": "...", "customer_id": "123-456-7890"}, ...]"""
    if not CONTAS_JSON.exists():
        raise RuntimeError(f"{CONTAS_JSON} não encontrado. Copie contas.example.json para contas.json e preencha.")
    contas = json.loads(CONTAS_JSON.read_text(encoding="utf-8"))
    saida = []
    for c in contas:
        cid = so_digitos(c.get("customer_id", ""))
        if not cid:
            raise RuntimeError(f"Conta sem customer_id em {CONTAS_JSON}: {c}")
        saida.append({"nome": c.get("nome") or cid, "customer_id": cid})
    return saida


def typebot_cfg():
    return {
        "token": exigir("TYPEBOT_API_TOKEN"),
        "builder": os.getenv("TYPEBOT_BUILDER_URL", "https://app.typebot.io").rstrip("/"),
        "viewer": os.getenv("TYPEBOT_VIEWER_URL", "https://typebot.co").rstrip("/"),
        "workspace_id": exigir("TYPEBOT_WORKSPACE_ID"),
        "folder_id": os.getenv("TYPEBOT_FOLDER_ID", "").strip() or None,
    }
