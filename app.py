from __future__ import annotations

import csv
import hmac
import io
import ipaddress
import json
import math
import os
import re
import secrets
import psycopg
from psycopg.rows import dict_row
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

from presentation import PRESENTATION_TEMPLATE, build_presentation_catalog

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template_string,
    request,
    send_file,
    send_from_directory,
    session,
    url_for,
)

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BASE_DIR / "dashboard"
PORTAL_FILE = "Portal Supermercado Figura.html"
UPDATE_MANIFEST_FILE = DASHBOARD_DIR / "dashboard_updates.json"

# Banco PostgreSQL externo (Neon). A Connection String deve ser cadastrada
# no Render como DATABASE_URL, nunca diretamente neste arquivo.
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
LOCAL_TIMEZONE = ZoneInfo("America/Sao_Paulo")

# A geolocalização por IP é opcional. Quando habilitada, o IP é consultado
# no serviço ipapi.co para estimar cidade/estado. Não identifica endereço exato.
GEOLOCATION_ENABLED = os.environ.get("GEOLOCATION_ENABLED", "false").strip().lower() in {
    "1", "true", "yes", "sim"
}

# Senhas e chave de sessão são configuradas nas Environment Variables do Render.
# Não coloque senhas diretamente neste arquivo nem no repositório Git.
SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
GERENCIA_PASSWORD = os.environ.get("GERENCIA_PASSWORD", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
CORRECTION_PASSWORD = os.environ.get("CORRECTION_PASSWORD", "").strip()

missing_env = [
    name
    for name, value in (
        ("SECRET_KEY", SECRET_KEY),
        ("GERENCIA_PASSWORD", GERENCIA_PASSWORD),
        ("ADMIN_PASSWORD", ADMIN_PASSWORD),
        ("DATABASE_URL", DATABASE_URL),
    )
    if not value
]
if missing_env:
    raise RuntimeError(
        "Configure no Render as variáveis de ambiente: " + ", ".join(missing_env)
    )

app = Flask(__name__)
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)

# Catálogo dos painéis publicados. Os nomes devem corresponder aos arquivos em /dashboard.
DASHBOARDS = {
    "flv-loja-1": {
        "file": "FLV Loja 1.html",
        "title": "FLV — Loja 1",
        "category": "FLV",
        "description": "Indicadores de frutas, legumes e verduras da primeira loja.",
        "icon": "🥬",
    },
    "flv-loja-2": {
        "file": "FLV Loja 2.html",
        "title": "FLV — Loja 2",
        "category": "FLV",
        "description": "Indicadores de frutas, legumes e verduras da segunda loja.",
        "icon": "🥬",
    },
    "flv-loja-3": {
        "file": "FLV Loja 3.html",
        "title": "FLV — Loja 3",
        "category": "FLV",
        "description": "Indicadores de frutas, legumes e verduras da terceira loja.",
        "icon": "🥬",
    },
    "acougue-loja-1": {
        "file": "Açougue Loja 1.html",
        "title": "Açougue — Loja 1",
        "category": "Açougue",
        "description": "Acompanhamento dos indicadores operacionais do açougue.",
        "icon": "🥩",
    },
    "acougue-loja-2": {
        "file": "Açougue Loja 2.html",
        "title": "Açougue — Loja 2",
        "category": "Açougue",
        "description": "Acompanhamento dos indicadores operacionais do açougue.",
        "icon": "🥩",
    },
    "acougue-loja-3": {
        "file": "Açougue Loja 3.html",
        "title": "Açougue — Loja 3",
        "category": "Açougue",
        "description": "Acompanhamento dos indicadores operacionais do açougue.",
        "icon": "🥩",
    },
    "padaria-loja-1": {
        "file": "Padaria Loja 1.html",
        "title": "Padaria — Loja 1",
        "category": "Padaria",
        "description": "Indicadores de produção, vendas e desempenho da padaria.",
        "icon": "🥐",
    },
    "padaria-loja-2": {
        "file": "Padaria Loja 2.html",
        "title": "Padaria — Loja 2",
        "category": "Padaria",
        "description": "Indicadores de produção, vendas e desempenho da padaria.",
        "icon": "🥐",
    },
    "padaria-loja-3": {
        "file": "Padaria Loja 3.html",
        "title": "Padaria — Loja 3",
        "category": "Padaria",
        "description": "Indicadores de produção, vendas e desempenho da padaria.",
        "icon": "🥐",
    },
    "controle-frente-caixa": {
        "file": "Controle de Frente de Caixa.html",
        "title": "Frente de Caixa",
        "category": "Frente de Caixa",
        "description": "Controle e acompanhamento dos indicadores de frente de caixa.",
        "icon": "🧾",
    },
    "gestao-de-troca": {
        "file": "Gestão de Troca.html",
        "title": "Gestão de Trocas",
        "category": "Administrativo",
        "description": "Acompanhamento das trocas e movimentações de saldo.",
        "icon": "🔄",
    },
    "restaurante": {
        "file": "Restaurante.html",
        "title": "Restaurante",
        "category": "Administrativo",
        "description": "Indicadores e acompanhamento do restaurante.",
        "icon": "🍽️",
    },
    "controle-de-estoque": {
        "file": "Controle de Estoque.html",
        "title": "Controle de Estoque",
        "category": "Administrativo",
        "description": "Acompanhamento de dias de estoque, valores em reais e acurácia das três lojas.",
        "icon": "📦",
    },
    "comparativo-mensal-lojas": {
        "file": "Comparativo Mensal entre Lojas.html",
        "title": "Comparativo Mensal entre Lojas",
        "category": "Comparativo",
        "description": "Compare mensalmente venda, perda em reais e perda percentual de FLV, Açougue e Padaria nas três lojas.",
        "icon": "📊",
    },
    "entrada-de-trocas": {
        "file": "Entrada de Trocas.html",
        "title": "Entrada de Trocas",
        "category": "Trocas",
        "description": "Acompanhamento das entradas de trocas e movimentações registradas.",
        "icon": "📥",
    },
    "rentabilidade-loja-1": {
        "file": "Rentabilidade Loja 1.html",
        "title": "Rentabilidade — Loja 1",
        "category": "RENTABILIDADE",
        "description": "Acompanhamento semanal do percentual de rentabilidade final por seção.",
        "icon": "📈",
    },
    "rentabilidade-loja-2": {
        "file": "Rentabilidade Loja 2.html",
        "title": "Rentabilidade — Loja 2",
        "category": "RENTABILIDADE",
        "description": "Acompanhamento semanal do percentual de rentabilidade final por seção.",
        "icon": "📈",
    },
    "rentabilidade-loja-3": {
        "file": "Rentabilidade Loja 3.html",
        "title": "Rentabilidade — Loja 3",
        "category": "RENTABILIDADE",
        "description": "Acompanhamento semanal do percentual de rentabilidade final por seção.",
        "icon": "📈",
    },
    "rentabilidade-comparativo": {
        "file": "Rentabilidade Comparativo.html",
        "title": "RENTABILIDADE",
        "category": "RENTABILIDADE",
        "description": "Compare a rentabilidade final de cada seção entre as Lojas 1, 2 e 3, com histórico dos últimos 12 meses.",
        "icon": "📈",
    },
}

GERENCIA_SLUGS = {
    slug
    for slug, item in DASHBOARDS.items()
    if item["category"] in {"FLV", "Açougue", "Padaria", "Frente de Caixa", "Comparativo", "Trocas"}
}
ADMIN_SLUGS = set(DASHBOARDS)

# Painéis de Rentabilidade: os HTMLs individuais continuam cadastrados e
# publicados, mas somente o comparativo geral aparece como card na Área Administrativa.
RENTABILIDADE_LOJA_SLUGS = {
    "rentabilidade-loja-1",
    "rentabilidade-loja-2",
    "rentabilidade-loja-3",
}
RENTABILIDADE_COMPARATIVO_SLUG = "rentabilidade-comparativo"
RENTABILIDADE_SLUGS = RENTABILIDADE_LOJA_SLUGS | {RENTABILIDADE_COMPARATIVO_SLUG}
CORRECTION_ENABLED_SLUGS = {'acougue-loja-1', 'acougue-loja-2', 'acougue-loja-3', 'controle-de-estoque', 'entrada-de-trocas', 'flv-loja-1', 'flv-loja-2', 'flv-loja-3', 'gestao-de-troca', 'padaria-loja-1', 'padaria-loja-2', 'padaria-loja-3', 'restaurante', *RENTABILIDADE_SLUGS}

LOGIN_FAILURES: dict[tuple[str, str], tuple[int, float]] = {}
MAX_LOGIN_FAILURES = 5
LOCKOUT_SECONDS = 10 * 60

LOGIN_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Login — {{ area_title }} | Supermercado Figura</title>
<style>
:root{color-scheme:dark;--bg:#07111f;--panel:#101d30;--line:rgba(180,205,230,.15);--text:#edf4fb;--muted:#9aadc2;--accent:#43d3c2}
*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:22px;background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif;color:var(--text)}
.card{width:min(440px,100%);padding:32px;border:1px solid var(--line);border-radius:22px;background:linear-gradient(145deg,#14243a,#0c192a);box-shadow:0 18px 42px #0005}
.brand{font-size:12px;letter-spacing:.13em;color:var(--accent);font-weight:800}.mark{width:46px;height:46px;display:grid;place-items:center;border-radius:14px;background:#43d3c21c;border:1px solid #43d3c244;font-size:22px;margin-bottom:18px}
h1{font-size:27px;margin:12px 0 8px}p{color:var(--muted);line-height:1.55;font-size:14px}.field{margin-top:24px}label{display:block;font-size:13px;margin-bottom:9px;color:#c8d6e4}input{width:100%;padding:14px;border:1px solid var(--line);border-radius:11px;background:#091525;color:var(--text);font-size:15px;outline:none}input:focus{border-color:var(--accent);box-shadow:0 0 0 3px #43d3c21a}.btn{width:100%;margin-top:18px;padding:13px 16px;background:var(--accent);color:#06151b;border:0;border-radius:11px;font-weight:800;font-size:14px;cursor:pointer}.back{display:block;text-align:center;margin-top:20px;color:#b4c8db;font-size:13px;text-decoration:none}.error{margin-top:16px;padding:11px 13px;border-radius:10px;background:#a52a2a22;border:1px solid #e66a6a55;color:#ffd0d0;font-size:13px}.small{font-size:11px;color:#8297ad;margin-top:20px;text-align:center}
</style></head><body><main class="card"><div class="mark">◈</div><div class="brand">SUPERMERCADO FIGURA</div><h1>{{ area_title }}</h1><p>{{ area_description }}</p>
<form method="post" autocomplete="on"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><div class="field"><label for="password">Senha de acesso</label><input id="password" name="password" type="password" required autofocus autocomplete="current-password" placeholder="Digite sua senha"></div><button class="btn" type="submit">Entrar na área</button></form>
{% for message in get_flashed_messages() %}<div class="error">{{ message }}</div>{% endfor %}
<a class="back" href="/">← Voltar ao portal</a><div class="small">Acesso restrito • Não compartilhe sua senha</div></main></body></html>"""

AREA_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ area_title }} — Supermercado Figura</title>
<style>
:root{color-scheme:dark;--bg:#07111f;--panel:#101d30;--line:rgba(180,205,230,.15);--text:#edf4fb;--muted:#9aadc2;--accent:#43d3c2}
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--text);background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif}.shell{width:min(1180px,calc(100% - 36px));margin:auto;padding:30px 0 48px}.top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}.brand{font-size:12px;font-weight:800;letter-spacing:.13em;color:var(--accent)}.muted{color:var(--muted)}h1{font-size:clamp(26px,4vw,38px);margin:10px 0}.sub{color:var(--muted);line-height:1.6}.actions{display:flex;gap:10px;align-items:center}.link,.logout,.presentation-link{border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:#d5e4f2;background:#101d30;text-decoration:none;font-size:12px}.logout{cursor:pointer}.presentation-link{display:inline-flex;align-items:center;gap:7px;border-color:#43d3c288;background:linear-gradient(120deg,#17445a,#123044);color:#dffff9;font-weight:800;box-shadow:0 5px 18px #0002}.presentation-link:hover{border-color:var(--accent);transform:translateY(-1px)}.toolbar{display:flex;justify-content:space-between;gap:14px;align-items:center;flex-wrap:wrap;margin:28px 0 14px}.search{width:min(330px,100%);padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:#0d1a2b;color:var(--text)}.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}.filter{border:1px solid var(--line);border-radius:99px;padding:8px 12px;color:#c0d0df;background:#0d1a2b;cursor:pointer;font-size:12px}.filter.active{background:var(--accent);border-color:var(--accent);color:#06151b}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.card{min-height:190px;display:flex;flex-direction:column;text-decoration:none;color:var(--text);padding:18px;border:1px solid var(--line);border-radius:17px;background:linear-gradient(145deg,#122238,#0c192a)}.card:hover{border-color:#43d3c288;transform:translateY(-2px)}.head{display:flex;justify-content:space-between;align-items:center}.icon{font-size:22px}.tag{font-size:10px;color:#91dbd1;background:#43d3c21a;padding:6px 9px;border-radius:99px}.card h2{font-size:16px;margin:18px 0 7px}.card p{font-size:12px;color:var(--muted);line-height:1.5;margin:0}.updated{display:flex;align-items:center;gap:6px;margin-top:12px;color:#91a9bf;font-size:11px;line-height:1.4}.updated .clock{font-size:12px}.card-actions{display:flex;gap:16px;flex-wrap:wrap;margin-top:auto;padding-top:15px}.open,.download{color:#a6e8de;font-size:12px;font-weight:700;text-decoration:none}.download{color:#b9c9db}.empty{display:none;color:var(--muted);padding:24px;text-align:center}.foot{margin-top:28px;color:#71869d;font-size:11px}.monitor-link{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:18px 20px;margin:24px 0 8px;border:1px solid #43d3c255;border-radius:15px;background:linear-gradient(110deg,#123447,#102238);color:var(--text);text-decoration:none}.monitor-link strong{display:block;margin-bottom:5px}.monitor-link span{font-size:12px;color:#a9c0d2;line-height:1.5}.monitor-link .arrow{font-size:22px;color:var(--accent)}@media(max-width:850px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:560px){.grid{grid-template-columns:1fr}.shell{width:calc(100% - 26px)}.actions{width:100%;justify-content:space-between}.monitor-link{align-items:flex-start}}
</style></head><body><main class="shell"><header class="top"><div><div class="brand">SUPERMERCADO FIGURA • CENTRAL DE INDICADORES</div><h1>{{ area_title }}</h1><div class="sub">{{ area_description }}</div></div><div class="actions">{% if monitoring_enabled %}<a class="presentation-link" href="{{ url_for('apresentacao') }}">▣ &nbsp; APRESENTAÇÃO</a>{% endif %}<a class="link" href="/">Portal inicial</a><form method="post" action="/logout"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="logout" type="submit">Sair</button></form></div></header>
{% if monitoring_enabled %}<a class="monitor-link" href="{{ url_for('monitoramento') }}"><div><strong>◷ &nbsp; MONITORAMENTO DE ACESSOS E DOWNLOADS</strong><span>Consulte quem acessou, quais dashboards foram visualizados ou baixados, horários, IPs e localização aproximada quando habilitada.</span></div><span class="arrow">→</span></a>{% endif %}
<div class="toolbar"><strong>{{ dashboards|length }} dashboards disponíveis</strong><input id="search" class="search" type="search" placeholder="Buscar por painel ou setor" aria-label="Buscar dashboards"></div>
<div class="filters"><button class="filter active" data-filter="Todos">Todos</button>{% for category in categories %}<button class="filter" data-filter="{{ category }}">{{ category }}</button>{% endfor %}</div>
<section id="grid" class="grid">{% for item in dashboards %}<article class="card" data-category="{{ item.category }}" data-title="{{ item.title }} {{ item.category }}"><div class="head"><span class="icon">{{ item.icon }}</span><span class="tag">{{ item.category }}</span></div><h2>{{ item.title }}</h2><p>{{ item.description }}</p><div class="updated"><span class="clock">◷</span><span>Última atualização: {{ item.last_updated }}</span></div><div class="card-actions"><a class="open" href="{{ url_for('abrir_dashboard', slug=item.slug) }}">Abrir dashboard →</a><a class="download" href="{{ url_for('baixar_dashboard', slug=item.slug) }}">Baixar HTML ↓</a></div></article>{% endfor %}</section><div id="empty" class="empty">Nenhum dashboard corresponde à busca.</div><footer class="foot">Supermercado Figura • Área de acesso restrito</footer></main>
<script>
const cards=[...document.querySelectorAll('.card')],buttons=[...document.querySelectorAll('.filter')],search=document.getElementById('search'),empty=document.getElementById('empty');let active='Todos';function filterCards(){const term=search.value.trim().toLocaleLowerCase('pt-BR');let count=0;cards.forEach(card=>{const ok=(active==='Todos'||card.dataset.category===active)&&card.dataset.title.toLocaleLowerCase('pt-BR').includes(term);card.style.display=ok?'flex':'none';if(ok)count++;});empty.style.display=count?'none':'block';}buttons.forEach(button=>button.addEventListener('click',()=>{active=button.dataset.filter;buttons.forEach(item=>item.classList.toggle('active',item===button));filterCards();}));search.addEventListener('input',filterCards);
</script></body></html>"""

MONITOR_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monitoramento — Supermercado Figura</title>
<style>
:root{color-scheme:dark;--bg:#07111f;--panel:#101d30;--line:rgba(180,205,230,.15);--text:#edf4fb;--muted:#9aadc2;--accent:#43d3c2}
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--text);background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif}.shell{width:min(1400px,calc(100% - 36px));margin:auto;padding:28px 0 48px}.top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}.brand{font-size:12px;font-weight:800;letter-spacing:.13em;color:var(--accent)}h1{font-size:clamp(25px,4vw,36px);margin:9px 0}.sub,.muted{color:var(--muted);line-height:1.55}.actions{display:flex;gap:9px;align-items:center}.link,.logout{border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:#d5e4f2;background:#101d30;text-decoration:none;font-size:12px}.logout{cursor:pointer}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:24px 0}.stat{padding:17px;border:1px solid var(--line);border-radius:14px;background:linear-gradient(145deg,#122238,#0c192a)}.stat-label{color:var(--muted);font-size:12px}.stat-value{font-size:27px;font-weight:800;margin-top:7px}.tabs{display:flex;gap:8px;margin:20px 0 14px}.tab{display:inline-block;border:1px solid var(--line);border-radius:10px;padding:10px 15px;color:#c4d5e5;background:#0d1a2b;text-decoration:none;font-size:13px}.tab.active{background:var(--accent);border-color:var(--accent);color:#06151b;font-weight:800}.filters{display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:14px;border:1px solid var(--line);border-radius:13px;background:#0e1b2c;margin-bottom:14px}.filters label{font-size:12px;color:#b5c7d8}.filters select,.filters input{padding:10px 11px;border:1px solid var(--line);border-radius:9px;background:#071525;color:var(--text)}.filters button,.export{padding:10px 13px;border:1px solid #43d3c255;border-radius:9px;background:#43d3c21a;color:#baf5ed;text-decoration:none;font-size:12px;cursor:pointer}.table-wrap{overflow:auto;border:1px solid var(--line);border-radius:13px;background:#0d1a2b}table{border-collapse:collapse;width:100%;min-width:930px}th,td{padding:12px 13px;border-bottom:1px solid var(--line);text-align:left;font-size:12px;vertical-align:top}th{position:sticky;top:0;background:#14243a;color:#b9cedf;font-weight:700}td{color:#e0eaf3}tr:last-child td{border-bottom:0}.empty{padding:28px;text-align:center;color:var(--muted)}.note{margin-top:14px;padding:13px 15px;border:1px solid var(--line);border-radius:11px;color:#9eb2c7;font-size:11px;line-height:1.6}.foot{margin-top:24px;color:#71869d;font-size:11px}@media(max-width:850px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:560px){.shell{width:calc(100% - 24px)}.stats{gap:8px}.stat{padding:13px}.stat-value{font-size:23px}.actions{width:100%;justify-content:space-between}.filters{align-items:stretch}.filters label{width:100%}}
</style></head><body><main class="shell">
<header class="top"><div><div class="brand">SUPERMERCADO FIGURA • ÁREA ADMINISTRATIVA</div><h1>Monitoramento de acessos e downloads</h1><div class="sub">Histórico de utilização do portal e dos arquivos disponibilizados.</div></div><div class="actions"><a class="link" href="{{ url_for('area', area='administrativa') }}">← Área administrativa</a><form method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="logout" type="submit">Sair</button></form></div></header>
<section class="stats"><div class="stat"><div class="stat-label">Acessos nos últimos 30 dias</div><div class="stat-value">{{ stats.accesses_30 }}</div></div><div class="stat"><div class="stat-label">Downloads nos últimos 30 dias</div><div class="stat-value">{{ stats.downloads_30 }}</div></div><div class="stat"><div class="stat-label">IPs distintos nos últimos 30 dias</div><div class="stat-value">{{ stats.unique_ips_30 }}</div></div><div class="stat"><div class="stat-label">Registros exibidos</div><div class="stat-value">{{ records|length }}</div></div></section>
<nav class="tabs"><a class="tab {{ 'active' if kind == 'acessos' else '' }}" href="{{ url_for('monitoramento', tipo='acessos', dias=days, q=query) }}">Histórico de acessos</a><a class="tab {{ 'active' if kind == 'downloads' else '' }}" href="{{ url_for('monitoramento', tipo='downloads', dias=days, q=query) }}">Histórico de downloads</a></nav>
<form class="filters" method="get" action="{{ url_for('monitoramento') }}"><input type="hidden" name="tipo" value="{{ kind }}"><label for="dias">Período</label><select id="dias" name="dias"><option value="7" {{ 'selected' if days == '7' else '' }}>Últimos 7 dias</option><option value="30" {{ 'selected' if days == '30' else '' }}>Últimos 30 dias</option><option value="90" {{ 'selected' if days == '90' else '' }}>Últimos 90 dias</option><option value="365" {{ 'selected' if days == '365' else '' }}>Últimos 12 meses</option><option value="todos" {{ 'selected' if days == 'todos' else '' }}>Todo o histórico</option></select><label for="q">Pesquisar</label><input id="q" name="q" value="{{ query }}" placeholder="IP, cidade, área ou arquivo" maxlength="100"><button type="submit">Aplicar filtros</button><a class="export" href="{{ url_for('exportar_historico', tipo=kind, dias=days, q=query) }}">Exportar CSV / Excel ↓</a></form>
<div class="table-wrap">{% if records %}<table><thead><tr><th>Data e horário</th><th>Evento</th><th>Área</th><th>Arquivo / página</th><th>IP</th><th>Localização aproximada</th><th>Dispositivo / navegador</th></tr></thead><tbody>{% for row in records %}<tr><td>{{ row.local_time }}</td><td>{{ row.event_name }}</td><td>{{ row.area or 'Não identificada' }}</td><td>{{ row.resource or '—' }}</td><td>{{ row.ip or 'Não identificado' }}</td><td>{{ row.location or 'Não disponível' }}</td><td>{{ row.user_agent or 'Não identificado' }}</td></tr>{% endfor %}</tbody></table>{% else %}<div class="empty">Nenhum registro encontrado para os filtros selecionados.</div>{% endif %}</div>
<div class="note"><strong>Importante:</strong> o IP pode indicar uma localização aproximada, não um endereço residencial. A cidade/UF depende da ativação da geolocalização por IP. O portal utiliza senhas compartilhadas por área; portanto, o histórico identifica a área, o IP e o dispositivo, mas não comprova o nome da pessoa que estava usando o acesso. Os registros são gerados a partir dos acessos e dos botões de download do próprio portal.</div><footer class="foot">Supermercado Figura • Monitoramento restrito à Área Administrativa</footer></main></body></html>"""


@contextmanager
def database_connection():
    """Abre uma conexão PostgreSQL e confirma ou desfaz a transação."""
    connection = psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=10,
    )
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def initialize_database() -> None:
    """Cria as tabelas e índices no PostgreSQL, se ainda não existirem."""
    with database_connection() as connection:
        connection.execute(
            """CREATE TABLE IF NOT EXISTS portal_events (
                id BIGSERIAL PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL,
                event_type TEXT NOT NULL,
                event_name TEXT NOT NULL,
                area TEXT,
                resource TEXT,
                ip TEXT,
                city TEXT,
                region TEXT,
                country TEXT,
                user_agent TEXT
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_portal_events_created_at ON portal_events(created_at)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_portal_events_type ON portal_events(event_type)"
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS geo_cache (
                ip TEXT PRIMARY KEY,
                city TEXT,
                region TEXT,
                country TEXT,
                updated_at TIMESTAMPTZ NOT NULL
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS dashboard_corrections (
                id BIGSERIAL PRIMARY KEY,
                dashboard_slug TEXT NOT NULL,
                trace_key TEXT NOT NULL,
                point_key TEXT NOT NULL,
                series_name TEXT NOT NULL,
                x_label TEXT NOT NULL,
                original_value DOUBLE PRECISION,
                corrected_value DOUBLE PRECISION,
                note TEXT NOT NULL DEFAULT '',
                updated_by_role TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (dashboard_slug, trace_key, point_key)
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_dashboard_corrections_slug ON dashboard_corrections(dashboard_slug)"
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS saved_presentations (
                id BIGSERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                slide_ids JSONB NOT NULL,
                interval_seconds INTEGER NOT NULL DEFAULT 20,
                mode TEXT NOT NULL DEFAULT 'automatic',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_saved_presentations_updated_at ON saved_presentations(updated_at DESC)"
        )

initialize_database()


def current_role() -> str | None:
    role = session.get("role")
    return role if role in {"gerencia", "administrativa"} else None


def require_dashboard_access(slug: str):
    role = current_role()
    if role is None:
        return redirect(url_for("portal"))
    if slug not in DASHBOARDS:
        abort(404)
    if role == "gerencia" and slug not in GERENCIA_SLUGS:
        abort(403)
    return None


def csrf_value() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def check_csrf() -> None:
    expected = session.get("csrf_token", "")
    supplied = request.headers.get("X-CSRF-Token", "") or request.form.get("csrf_token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        abort(400, description="Solicitação inválida. Atualize a página e tente novamente.")


def client_ip() -> str:
    """Obtém o primeiro IP informado pelo proxy do serviço ou o IP direto."""
    forwarded = request.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
    candidate = forwarded or request.remote_addr or ""
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return ""


def lookup_ip_location(ip: str) -> tuple[str, str, str]:
    """Retorna cidade, região e país aproximados; consulta externa somente se habilitada."""
    if not GEOLOCATION_ENABLED or not ip:
        return "", "", ""
    try:
        parsed_ip = ipaddress.ip_address(ip)
    except ValueError:
        return "", "", ""
    if not parsed_ip.is_global:
        return "", "", ""

    try:
        with database_connection() as connection:
            cached = connection.execute(
                "SELECT city, region, country FROM geo_cache WHERE ip = %s", (ip,)
            ).fetchone()
        if cached:
            return cached["city"] or "", cached["region"] or "", cached["country"] or ""

        url = f"https://ipapi.co/{ip}/json/"
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "SupermercadoFigura-Portal/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=2.5) as response:
            data = json.loads(response.read(100_000).decode("utf-8", errors="replace"))

        if not isinstance(data, dict) or data.get("error"):
            return "", "", ""

        city = str(data.get("city") or "")[:100]
        region = str(data.get("region") or data.get("region_code") or "")[:100]
        country = str(data.get("country_name") or data.get("country_code") or "")[:100]
        with database_connection() as connection:
            connection.execute(
                """INSERT INTO geo_cache(ip, city, region, country, updated_at)
                   VALUES (%s, %s, %s, %s, %s)
                   ON CONFLICT (ip) DO UPDATE SET
                       city = EXCLUDED.city,
                       region = EXCLUDED.region,
                       country = EXCLUDED.country,
                       updated_at = EXCLUDED.updated_at""",
                (ip, city, region, country, datetime.now(timezone.utc)),
            )
        return city, region, country
    except (OSError, urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError, psycopg.Error):
        app.logger.info("Não foi possível estimar a localização do IP %s.", ip)
        return "", "", ""


def record_event(
    event_type: str,
    event_name: str,
    *,
    area: str | None = None,
    resource: str | None = None,
) -> None:
    """Grava um evento sem interromper o funcionamento do portal em caso de falha."""
    ip = client_ip()
    city, region, country = lookup_ip_location(ip)
    user_agent = (request.user_agent.string or "")[:500]
    created_at = datetime.now(timezone.utc)
    try:
        with database_connection() as connection:
            connection.execute(
                """INSERT INTO portal_events
                   (created_at, event_type, event_name, area, resource, ip, city, region, country, user_agent)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (
                    created_at,
                    event_type,
                    event_name[:150],
                    area or current_role(),
                    resource[:250] if resource else None,
                    ip or None,
                    city or None,
                    region or None,
                    country or None,
                    user_agent or None,
                ),
            )
    except psycopg.Error:
        app.logger.exception("Falha ao registrar evento do portal.")


def load_dashboard_updates() -> dict[str, str]:
    """Lê o manifesto versionado junto aos HTMLs; datas mantêm o fuso de origem."""
    if not UPDATE_MANIFEST_FILE.is_file():
        return {}
    try:
        with UPDATE_MANIFEST_FILE.open("r", encoding="utf-8") as f:
            manifest = json.load(f)
    except (OSError, json.JSONDecodeError):
        app.logger.exception("Não foi possível ler o arquivo de datas dos dashboards.")
        return {}

    entries = manifest.get("dashboards", {}) if isinstance(manifest, dict) else {}
    if not isinstance(entries, dict):
        return {}

    normalized: dict[str, str] = {}
    for file_name, value in entries.items():
        timestamp = value
        if isinstance(value, dict):
            timestamp = value.get("updated_at")
        if isinstance(file_name, str) and isinstance(timestamp, str):
            normalized[Path(file_name).as_posix()] = timestamp
    return normalized


def format_dashboard_update(file_name: str, updates: dict[str, str]) -> str:
    timestamp = updates.get(Path(file_name).as_posix())
    if not timestamp:
        return "Data ainda não registrada"
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError:
        return "Data ainda não registrada"
    # Não converte para o fuso do servidor Render: preserva o horário local salvo pelo agente.
    return parsed.strftime("%d/%m/%Y às %H:%M")


def render_area(role: str):
    if role == "gerencia":
        slugs = GERENCIA_SLUGS
        title = "ÁREA GERÊNCIA"
        description = "Acesso aos indicadores de FLV, Açougue, Padaria, Frente de Caixa e Entrada de Trocas."
    else:
        slugs = ADMIN_SLUGS
        title = "ÁREA ADMINISTRATIVA"
        description = "Acesso a todos os dashboards publicados do Supermercado Figura."

    updates = load_dashboard_updates()
    items = []
    for slug, data in DASHBOARDS.items():
        # Mantém os três HTMLs individuais no catálogo e no /health, mas mostra
        # somente um card: RENTABILIDADE, que abre o comparativo das três lojas.
        if slug in slugs and slug not in RENTABILIDADE_LOJA_SLUGS:
            items.append(
                {
                    "slug": slug,
                    **data,
                    "last_updated": format_dashboard_update(data["file"], updates),
                }
            )
    categories = sorted({item["category"] for item in items})
    return render_template_string(
        AREA_TEMPLATE,
        area_title=title,
        area_description=description,
        dashboards=items,
        categories=categories,
        monitoring_enabled=(role == "administrativa"),
        csrf_token=csrf_value(),
    )


def localize_timestamp(timestamp) -> str:
    try:
        if isinstance(timestamp, str):
            parsed = datetime.fromisoformat(timestamp)
        elif isinstance(timestamp, datetime):
            parsed = timestamp
        else:
            return "—"
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(LOCAL_TIMEZONE).strftime("%d/%m/%Y %H:%M:%S")
    except (TypeError, ValueError):
        return str(timestamp or "—")


def period_start(days: str) -> str | None:
    if days == "todos":
        return None
    try:
        count = int(days)
    except (TypeError, ValueError):
        count = 30
    if count not in {7, 30, 90, 365}:
        count = 30
    return datetime.now(timezone.utc) - timedelta(days=count)


def query_events(kind: str, days: str, search_text: str = "", limit: int | None = 500):
    start = period_start(days)
    conditions = ["event_type = %s"]
    values: list[object] = [kind]
    if start:
        conditions.append("created_at >= %s")
        values.append(start)
    if search_text:
        conditions.append(
            "(COALESCE(ip,'') ILIKE %s OR COALESCE(city,'') ILIKE %s OR COALESCE(region,'') ILIKE %s "
            "OR COALESCE(area,'') ILIKE %s OR COALESCE(resource,'') ILIKE %s OR event_name ILIKE %s "
            "OR COALESCE(user_agent,'') ILIKE %s)"
        )
        pattern = f"%{search_text}%"
        values.extend([pattern] * 7)
    sql = "SELECT * FROM portal_events WHERE " + " AND ".join(conditions) + " ORDER BY created_at DESC"
    if limit is not None:
        sql += " LIMIT %s"
        values.append(limit)
    with database_connection() as connection:
        rows = connection.execute(sql, values).fetchall()
    results = []
    for row in rows:
        item = dict(row)
        location_parts = [part for part in (item.get("city"), item.get("region"), item.get("country")) if part]
        item["location"] = " - ".join(location_parts)
        item["local_time"] = localize_timestamp(item.get("created_at", ""))
        item["user_agent"] = (item.get("user_agent") or "")[:180]
        results.append(item)
    return results


def get_monitor_stats() -> dict[str, int]:
    start = datetime.now(timezone.utc) - timedelta(days=30)
    with database_connection() as connection:
        accesses = connection.execute(
            "SELECT COUNT(*) AS total FROM portal_events WHERE event_type='acesso' AND created_at >= %s", (start,)
        ).fetchone()["total"]
        downloads = connection.execute(
            "SELECT COUNT(*) AS total FROM portal_events WHERE event_type='download' AND created_at >= %s", (start,)
        ).fetchone()["total"]
        unique_ips = connection.execute(
            "SELECT COUNT(DISTINCT ip) AS total FROM portal_events WHERE created_at >= %s AND ip IS NOT NULL AND ip <> ''",
            (start,),
        ).fetchone()["total"]
    return {
        "accesses_30": int(accesses or 0),
        "downloads_30": int(downloads or 0),
        "unique_ips_30": int(unique_ips or 0),
    }


@app.after_request
def security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    if request.endpoint not in {"health"}:
        response.headers["Cache-Control"] = "no-store, private"
    return response


@app.route("/")
def portal():
    record_event("acesso", "Portal inicial")
    return send_from_directory(DASHBOARD_DIR, PORTAL_FILE)


@app.route("/login/<area>", methods=["GET", "POST"])
def login(area: str):
    if area not in {"gerencia", "administrativa"}:
        abort(404)

    if current_role() == area and request.method == "GET":
        return redirect(url_for("area", area=area))

    title = "ÁREA GERÊNCIA" if area == "gerencia" else "ÁREA ADMINISTRATIVA"
    description = (
        "Acesse os gráficos de FLV, Açougue, Padaria, Frente de Caixa e Entrada de Trocas."
        if area == "gerencia"
        else "Acesse todos os gráficos publicados no portal do Supermercado Figura."
    )

    if request.method == "POST":
        check_csrf()
        key = (client_ip() or "desconhecido", area)
        failures, locked_until = LOGIN_FAILURES.get(key, (0, 0.0))
        now = time.time()
        if locked_until > now:
            abort(429, description="Muitas tentativas. Aguarde alguns minutos e tente novamente.")

        expected_password = GERENCIA_PASSWORD if area == "gerencia" else ADMIN_PASSWORD
        supplied_password = request.form.get("password", "")
        if supplied_password and hmac.compare_digest(supplied_password, expected_password):
            LOGIN_FAILURES.pop(key, None)
            session.clear()  # Evita reutilização da sessão anterior.
            session.permanent = True
            session["role"] = area
            session["csrf_token"] = secrets.token_urlsafe(32)
            record_event("acesso", "Login realizado com sucesso", area=area)
            return redirect(url_for("area", area=area))

        failures += 1
        lock_time = now + LOCKOUT_SECONDS if failures >= MAX_LOGIN_FAILURES else 0.0
        LOGIN_FAILURES[key] = (0 if lock_time else failures, lock_time)
        flash("Senha incorreta. Confira a senha e tente novamente.")

    return render_template_string(
        LOGIN_TEMPLATE,
        area_title=title,
        area_description=description,
        csrf_token=csrf_value(),
    )


@app.route("/area/<area>")
def area(area: str):
    role = current_role()
    if role is None:
        return redirect(url_for("portal"))
    if area not in {"gerencia", "administrativa"}:
        abort(404)
    if role != area:
        abort(403)
    record_event("acesso", f"Área {area.title()} aberta", area=area)
    return render_area(role)


# === MODO APRESENTAÇÃO — EXCLUSIVO DA ÁREA ADMINISTRATIVA ===
def presentation_api_guard():
    role = current_role()
    if role is None:
        return jsonify({"error": "Sua sessão expirou. Entre novamente pelo Portal."}), 401
    if role != "administrativa":
        return jsonify({"error": "O Modo Apresentação está disponível somente na Área Administrativa."}), 403
    return None


def load_saved_presentations() -> list[dict]:
    with database_connection() as connection:
        rows = connection.execute(
            """SELECT id, name, slide_ids, interval_seconds, mode, created_at
               FROM saved_presentations
               ORDER BY updated_at DESC, id DESC"""
        ).fetchall()
    result = []
    for row in rows:
        slide_ids = row.get("slide_ids") or []
        if isinstance(slide_ids, str):
            try:
                slide_ids = json.loads(slide_ids)
            except json.JSONDecodeError:
                slide_ids = []
        if not isinstance(slide_ids, list):
            slide_ids = []
        result.append({
            "id": int(row["id"]),
            "name": str(row["name"]),
            "slide_ids": [str(value) for value in slide_ids],
            "interval_seconds": int(row.get("interval_seconds") or 20),
            "mode": row.get("mode") if row.get("mode") in {"automatic", "manual"} else "automatic",
            "created_at": localize_timestamp(row.get("created_at")),
        })
    return result


@app.route("/administrativa/apresentacao")
def apresentacao():
    denial = presentation_api_guard()
    if denial is not None:
        if current_role() is None:
            return redirect(url_for("portal"))
        abort(403)

    groups = build_presentation_catalog(
        DASHBOARDS,
        DASHBOARD_DIR,
        excluded_slugs=RENTABILIDADE_LOJA_SLUGS,
    )
    saved = load_saved_presentations()
    total_slides = sum(int(group.get("count", 0)) for group in groups)
    record_event(
        "acesso",
        f"Modo Apresentação aberto ({total_slides} gráficos disponíveis)",
        area="administrativa",
        resource="Modo Apresentação",
    )
    return render_template_string(
        PRESENTATION_TEMPLATE,
        groups=groups,
        total_slides=total_slides,
        saved_presentations=saved,
        csrf_token=csrf_value(),
    )


@app.route("/api/presentations", methods=["POST"])
def api_presentations():
    denial = presentation_api_guard()
    if denial is not None:
        return denial
    check_csrf()
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name") or "").strip()[:80]
    slide_ids = payload.get("slide_ids")
    mode = str(payload.get("mode") or "automatic")
    try:
        interval_seconds = int(payload.get("interval_seconds", 20))
    except (TypeError, ValueError):
        interval_seconds = 20

    if not name:
        return jsonify({"error": "Informe um nome para a apresentação."}), 400
    if mode not in {"automatic", "manual"}:
        return jsonify({"error": "Modo de apresentação inválido."}), 400
    if interval_seconds not in {10, 15, 20, 30, 45, 60}:
        return jsonify({"error": "Escolha um intervalo válido entre 10 e 60 segundos."}), 400
    if not isinstance(slide_ids, list) or not slide_ids or len(slide_ids) > 500:
        return jsonify({"error": "Selecione entre 1 e 500 gráficos."}), 400
    slide_ids = [str(value) for value in slide_ids]
    if len(set(slide_ids)) != len(slide_ids):
        return jsonify({"error": "A apresentação contém gráficos repetidos."}), 400

    groups = build_presentation_catalog(
        DASHBOARDS,
        DASHBOARD_DIR,
        excluded_slugs=RENTABILIDADE_LOJA_SLUGS,
    )
    valid_ids = {
        slide.get("id")
        for group in groups
        for slide in group.get("slides", [])
    }
    if any(slide_id not in valid_ids for slide_id in slide_ids):
        return jsonify({"error": "A seleção contém um gráfico que não está mais disponível. Atualize a página e tente novamente."}), 400

    with database_connection() as connection:
        row = connection.execute(
            """INSERT INTO saved_presentations
               (name, slide_ids, interval_seconds, mode, created_at, updated_at)
               VALUES (%s, %s::jsonb, %s, %s, NOW(), NOW())
               RETURNING id""",
            (name, json.dumps(slide_ids, ensure_ascii=False), interval_seconds, mode),
        ).fetchone()
    record_event(
        "acesso",
        f"Apresentação salva: {name}",
        area="administrativa",
        resource="Modo Apresentação",
    )
    return jsonify({
        "id": int(row["id"]),
        "name": name,
        "slide_ids": slide_ids,
        "interval_seconds": interval_seconds,
        "mode": mode,
    }), 201


@app.route("/api/presentations/<int:presentation_id>", methods=["DELETE"])
def api_delete_presentation(presentation_id: int):
    denial = presentation_api_guard()
    if denial is not None:
        return denial
    check_csrf()
    with database_connection() as connection:
        result = connection.execute(
            "DELETE FROM saved_presentations WHERE id = %s",
            (presentation_id,),
        )
        deleted = result.rowcount
    if not deleted:
        return jsonify({"error": "Apresentação não encontrada."}), 404
    record_event(
        "acesso",
        f"Apresentação salva excluída: {presentation_id}",
        area="administrativa",
        resource="Modo Apresentação",
    )
    return jsonify({"ok": True})


# === MODO DE CORREÇÃO SUPERMERCADO FIGURA ===
def correction_api_guard(slug: str):
    """Protege a API com a mesma sessão e as permissões do Portal."""
    if slug not in CORRECTION_ENABLED_SLUGS or slug not in DASHBOARDS:
        return jsonify({"error": "Modo de correção não habilitado para este painel."}), 404
    role = current_role()
    if role is None:
        return jsonify({"error": "Sua sessão expirou. Entre novamente pelo Portal."}), 401
    if role == "gerencia" and slug not in GERENCIA_SLUGS:
        return jsonify({"error": "Acesso não autorizado."}), 403
    return None


CORRECTION_FAILURES: dict[str, tuple[int, float]] = {}
CORRECTION_MAX_FAILURES = 5
CORRECTION_LOCKOUT_SECONDS = 10 * 60


def correction_password_valid(payload: dict) -> bool:
    """A senha é lida somente do servidor e tentativas repetidas são limitadas."""
    key = client_ip() or session.get("csrf_token", "sessao-sem-token")
    now = time.time()
    failures, locked_until = CORRECTION_FAILURES.get(key, (0, 0.0))
    if locked_until and now < locked_until:
        return False
    if locked_until and now >= locked_until:
        failures = 0
        locked_until = 0.0

    supplied = str(payload.get("password", ""))
    valid = bool(CORRECTION_PASSWORD) and hmac.compare_digest(
        supplied, CORRECTION_PASSWORD
    )
    if valid:
        CORRECTION_FAILURES.pop(key, None)
        return True

    failures += 1
    if failures >= CORRECTION_MAX_FAILURES:
        CORRECTION_FAILURES[key] = (0, now + CORRECTION_LOCKOUT_SECONDS)
    else:
        CORRECTION_FAILURES[key] = (failures, locked_until)
    return False


def correction_number(value, field_name: str, optional: bool = True):
    if value is None and optional:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        abort(400, description=f"Campo numérico inválido: {field_name}.")
    if not math.isfinite(number):
        abort(400, description=f"Campo numérico inválido: {field_name}.")
    return number


# === EVENTOS DOS DASHBOARDS — SUPERMERCADO FIGURA ===
def ensure_dashboard_events_table(connection):
    """Cria a tabela de eventos sob demanda, sem alterar a tabela de correções."""
    connection.execute(
        """CREATE TABLE IF NOT EXISTS dashboard_events (
            id BIGSERIAL PRIMARY KEY,
            dashboard_slug TEXT NOT NULL,
            title TEXT NOT NULL,
            x_value TEXT NOT NULL,
            x_label TEXT NOT NULL,
            y_value DOUBLE PRECISION NOT NULL,
            series_name TEXT NOT NULL DEFAULT '',
            targets TEXT NOT NULL DEFAULT '[\"graph1\"]',
            created_by_role TEXT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )"""
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_dashboard_events_slug ON dashboard_events(dashboard_slug)"
    )


@app.route("/api/events/<slug>", methods=["GET"])
def listar_eventos_dashboard(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    with database_connection() as connection:
        ensure_dashboard_events_table(connection)
        rows = connection.execute(
            """SELECT id, title, x_value, x_label, y_value, series_name,
                      targets, created_by_role, created_at
               FROM dashboard_events WHERE dashboard_slug = %s
               ORDER BY created_at DESC, id DESC""",
            (slug,),
        ).fetchall()
    events = []
    for row in rows:
        try:
            targets = json.loads(row["targets"] or '["graph1"]')
        except (TypeError, ValueError):
            targets = ["graph1"]
        events.append({
            "id": row["id"], "title": row["title"],
            "x_value": row["x_value"], "x_label": row["x_label"],
            "y_value": row["y_value"], "series_name": row["series_name"],
            "targets": targets,
            "created_by_role": row["created_by_role"],
            "created_at": row["created_at"].isoformat() if row["created_at"] else None,
        })
    return jsonify({"events": events, "csrf_token": csrf_value()})


@app.route("/api/events/<slug>", methods=["POST"])
def salvar_evento_dashboard(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()
    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503
    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta. O evento não foi salvo."}), 403

    title = str(payload.get("title", "")).strip()[:120]
    x_value = str(payload.get("x_value", "")).strip()[:200]
    x_label = str(payload.get("x_label", "")).strip()[:200]
    series_name = str(payload.get("series_name", "")).strip()[:200]
    y_value = correction_number(payload.get("y_value"), "y_value", optional=False)
    targets = payload.get("targets", ["graph1"])
    if slug == "restaurante":
        allowed_targets = {
            "buffet", "buffet-livre", "marmita-l3", "marmita-l1",
            "marmita-fit", "mesa-quente", "festival-sopa", "descarte-kg",
            "custo-venda", "uso-consumo-rs", "uso-consumo-pct",
            "almoco-funcionarios", "venda-custo-total", "cmv", "cmo",
            "cmv-cmo-combinado", "lucro",
        }
    elif slug == "controle-de-estoque":
        allowed_targets = {
            'ce-geral-dias',
            'ce-geral-valor',
            'ce-geral-acuracia',
            'ce-loja1-acougue-valor',
            'ce-loja1-acougue-dias',
            'ce-loja1-acougue-congelado-valor',
            'ce-loja1-acougue-resfriado-valor',
            'ce-loja1-bazar-valor',
            'ce-loja1-bazar-dias',
            'ce-loja1-bebidas-valor',
            'ce-loja1-bebidas-dias',
            'ce-loja1-brindes-valor',
            'ce-loja1-congelados-valor',
            'ce-loja1-congelados-dias',
            'ce-loja1-eletro-valor',
            'ce-loja1-eletro-dias',
            'ce-loja1-embutidos-valor',
            'ce-loja1-embutidos-dias',
            'ce-loja1-fiambreria-valor',
            'ce-loja1-fiambreria-dias',
            'ce-loja1-flv-valor',
            'ce-loja1-flv-dias',
            'ce-loja1-frios-valor',
            'ce-loja1-frios-dias',
            'ce-loja1-gas-e-agua-valor',
            'ce-loja1-gas-e-agua-dias',
            'ce-loja1-graneis-valor',
            'ce-loja1-graneis-dias',
            'ce-loja1-leite-valor',
            'ce-loja1-leite-dias',
            'ce-loja1-limpeza-valor',
            'ce-loja1-limpeza-dias',
            'ce-loja1-mercearia-doce-valor',
            'ce-loja1-mercearia-doce-dias',
            'ce-loja1-mercearia-pesada-valor',
            'ce-loja1-mercearia-pesada-dias',
            'ce-loja1-mercearia-salgada-valor',
            'ce-loja1-mercearia-salgada-dias',
            'ce-loja1-padaria-valor',
            'ce-loja1-padaria-dias',
            'ce-loja1-perfumaria-valor',
            'ce-loja1-perfumaria-dias',
            'ce-loja1-pet-shop-valor',
            'ce-loja1-pet-shop-dias',
            'ce-loja1-suplementos-valor',
            'ce-loja1-suplementos-dias',
            'ce-loja1-tabacaria-valor',
            'ce-loja1-tabacaria-dias',
            'ce-loja1-acougue-acuracia',
            'ce-loja1-bazar-acuracia',
            'ce-loja1-bebidas-acuracia',
            'ce-loja1-congelados-acuracia',
            'ce-loja1-eletro-acuracia',
            'ce-loja1-embutidos-acuracia',
            'ce-loja1-fiambreria-acuracia',
            'ce-loja1-flv-acuracia',
            'ce-loja1-frios-acuracia',
            'ce-loja1-gas-e-agua-acuracia',
            'ce-loja1-graneis-acuracia',
            'ce-loja1-leite-acuracia',
            'ce-loja1-limpeza-acuracia',
            'ce-loja1-mercearia-doce-acuracia',
            'ce-loja1-mercearia-pesada-acuracia',
            'ce-loja1-mercearia-salgada-acuracia',
            'ce-loja1-padaria-acuracia',
            'ce-loja1-perfumaria-acuracia',
            'ce-loja1-pet-shop-acuracia',
            'ce-loja1-suplementos-acuracia',
            'ce-loja1-tabacaria-acuracia',
            'ce-loja2-acougue-valor',
            'ce-loja2-acougue-dias',
            'ce-loja2-acougue-congelado-valor',
            'ce-loja2-acougue-resfriado-valor',
            'ce-loja2-bazar-valor',
            'ce-loja2-bazar-dias',
            'ce-loja2-bebidas-valor',
            'ce-loja2-bebidas-dias',
            'ce-loja2-brindes-valor',
            'ce-loja2-congelados-valor',
            'ce-loja2-congelados-dias',
            'ce-loja2-eletro-valor',
            'ce-loja2-eletro-dias',
            'ce-loja2-embutidos-valor',
            'ce-loja2-embutidos-dias',
            'ce-loja2-fiambreria-valor',
            'ce-loja2-fiambreria-dias',
            'ce-loja2-flv-valor',
            'ce-loja2-flv-dias',
            'ce-loja2-frios-valor',
            'ce-loja2-frios-dias',
            'ce-loja2-gas-e-agua-valor',
            'ce-loja2-gas-e-agua-dias',
            'ce-loja2-graneis-valor',
            'ce-loja2-graneis-dias',
            'ce-loja2-leite-valor',
            'ce-loja2-leite-dias',
            'ce-loja2-limpeza-valor',
            'ce-loja2-limpeza-dias',
            'ce-loja2-mercearia-doce-valor',
            'ce-loja2-mercearia-doce-dias',
            'ce-loja2-mercearia-pesada-valor',
            'ce-loja2-mercearia-pesada-dias',
            'ce-loja2-mercearia-salgada-valor',
            'ce-loja2-mercearia-salgada-dias',
            'ce-loja2-padaria-valor',
            'ce-loja2-padaria-dias',
            'ce-loja2-perfumaria-valor',
            'ce-loja2-perfumaria-dias',
            'ce-loja2-pet-shop-valor',
            'ce-loja2-pet-shop-dias',
            'ce-loja2-suplementos-valor',
            'ce-loja2-suplementos-dias',
            'ce-loja2-tabacaria-valor',
            'ce-loja2-tabacaria-dias',
            'ce-loja2-acougue-acuracia',
            'ce-loja2-bazar-acuracia',
            'ce-loja2-bebidas-acuracia',
            'ce-loja2-congelados-acuracia',
            'ce-loja2-eletro-acuracia',
            'ce-loja2-embutidos-acuracia',
            'ce-loja2-fiambreria-acuracia',
            'ce-loja2-flv-acuracia',
            'ce-loja2-frios-acuracia',
            'ce-loja2-gas-e-agua-acuracia',
            'ce-loja2-graneis-acuracia',
            'ce-loja2-leite-acuracia',
            'ce-loja2-limpeza-acuracia',
            'ce-loja2-mercearia-doce-acuracia',
            'ce-loja2-mercearia-pesada-acuracia',
            'ce-loja2-mercearia-salgada-acuracia',
            'ce-loja2-padaria-acuracia',
            'ce-loja2-perfumaria-acuracia',
            'ce-loja2-pet-shop-acuracia',
            'ce-loja2-suplementos-acuracia',
            'ce-loja2-tabacaria-acuracia',
            'ce-loja3-acougue-valor',
            'ce-loja3-acougue-dias',
            'ce-loja3-acougue-congelado-valor',
            'ce-loja3-acougue-resfriado-valor',
            'ce-loja3-bazar-valor',
            'ce-loja3-bazar-dias',
            'ce-loja3-bebidas-valor',
            'ce-loja3-bebidas-dias',
            'ce-loja3-brindes-valor',
            'ce-loja3-congelados-valor',
            'ce-loja3-congelados-dias',
            'ce-loja3-eletro-valor',
            'ce-loja3-eletro-dias',
            'ce-loja3-embutidos-valor',
            'ce-loja3-embutidos-dias',
            'ce-loja3-fiambreria-valor',
            'ce-loja3-fiambreria-dias',
            'ce-loja3-flv-valor',
            'ce-loja3-flv-dias',
            'ce-loja3-frios-valor',
            'ce-loja3-frios-dias',
            'ce-loja3-gas-e-agua-valor',
            'ce-loja3-gas-e-agua-dias',
            'ce-loja3-graneis-valor',
            'ce-loja3-graneis-dias',
            'ce-loja3-leite-valor',
            'ce-loja3-leite-dias',
            'ce-loja3-limpeza-valor',
            'ce-loja3-limpeza-dias',
            'ce-loja3-mercearia-doce-valor',
            'ce-loja3-mercearia-doce-dias',
            'ce-loja3-mercearia-pesada-valor',
            'ce-loja3-mercearia-pesada-dias',
            'ce-loja3-mercearia-salgada-valor',
            'ce-loja3-mercearia-salgada-dias',
            'ce-loja3-padaria-valor',
            'ce-loja3-padaria-dias',
            'ce-loja3-perfumaria-valor',
            'ce-loja3-perfumaria-dias',
            'ce-loja3-pet-shop-valor',
            'ce-loja3-pet-shop-dias',
            'ce-loja3-suplementos-valor',
            'ce-loja3-suplementos-dias',
            'ce-loja3-tabacaria-valor',
            'ce-loja3-tabacaria-dias',
            'ce-loja3-acougue-acuracia',
            'ce-loja3-bazar-acuracia',
            'ce-loja3-bebidas-acuracia',
            'ce-loja3-congelados-acuracia',
            'ce-loja3-eletro-acuracia',
            'ce-loja3-embutidos-acuracia',
            'ce-loja3-fiambreria-acuracia',
            'ce-loja3-flv-acuracia',
            'ce-loja3-frios-acuracia',
            'ce-loja3-gas-e-agua-acuracia',
            'ce-loja3-graneis-acuracia',
            'ce-loja3-leite-acuracia',
            'ce-loja3-limpeza-acuracia',
            'ce-loja3-mercearia-doce-acuracia',
            'ce-loja3-mercearia-pesada-acuracia',
            'ce-loja3-mercearia-salgada-acuracia',
            'ce-loja3-padaria-acuracia',
            'ce-loja3-perfumaria-acuracia',
            'ce-loja3-pet-shop-acuracia',
            'ce-loja3-suplementos-acuracia',
            'ce-loja3-tabacaria-acuracia'
        }
    elif slug == "gestao-de-troca":
        allowed_targets = {
            'gt-entradas',
            'gt-saldo',
            'gt-saidas'
        }
    elif slug == "entrada-de-trocas":
        allowed_targets = {
            'entrada-trocas-grafico'
        }
    elif slug in RENTABILIDADE_SLUGS:
        # Os dashboards de Rentabilidade têm um gráfico por seção. Aceita IDs
        # previsíveis para gráficos/seções, sem permitir seletores arbitrários.
        allowed_targets = set()
    else:
        allowed_targets = {"graph1", "graph2", "graph3", "graph4"}
    if not isinstance(targets, list):
        return jsonify({"error": "Selecione os gráficos nos quais o evento deve aparecer."}), 400
    targets = list(dict.fromkeys(str(item) for item in targets))
    if slug in RENTABILIDADE_SLUGS:
        def valid_rentabilidade_target(item: str) -> bool:
            return bool(re.fullmatch(
                r"(?:graph|grafico|secao|rentabilidade)[-_]?[a-z0-9][a-z0-9_-]{0,100}",
                item,
                flags=re.IGNORECASE,
            ))
        invalid_targets = [item for item in targets if not valid_rentabilidade_target(item)]
    else:
        invalid_targets = [item for item in targets if item not in allowed_targets]
    if invalid_targets:
        return jsonify({"error": "Um dos gráficos selecionados é inválido."}), 400
    if slug in RENTABILIDADE_SLUGS and not targets:
        return jsonify({"error": "Selecione ao menos um gráfico de seção para o evento."}), 400
    if slug not in {'controle-de-estoque', 'entrada-de-trocas', 'gestao-de-troca', 'restaurante', *RENTABILIDADE_SLUGS} and "graph1" not in targets:
        targets.insert(0, "graph1")
    if not title or not x_value or not x_label:
        return jsonify({"error": "Selecione um ponto de um gráfico e informe a descrição do evento."}), 400

    with database_connection() as connection:
        ensure_dashboard_events_table(connection)
        cursor = connection.execute(
            """INSERT INTO dashboard_events
               (dashboard_slug, title, x_value, x_label, y_value, series_name,
                targets, created_by_role, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
               RETURNING id""",
            (slug, title, x_value, x_label, y_value, series_name,
             json.dumps(targets, ensure_ascii=False), current_role()),
        )
        row = cursor.fetchone()
        event_id = row["id"] if row else None

    record_event(
        "evento",
        f"Evento '{title}' marcado no painel {DASHBOARDS[slug]['title']}",
        area=current_role(),
        resource=DASHBOARDS[slug]["file"],
    )
    return jsonify({"ok": True, "id": event_id})


@app.route("/api/events/<slug>/<int:event_id>", methods=["DELETE"])
def excluir_evento_dashboard(slug: str, event_id: int):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()
    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503
    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta. O evento não foi excluído."}), 403
    with database_connection() as connection:
        ensure_dashboard_events_table(connection)
        result = connection.execute(
            "DELETE FROM dashboard_events WHERE dashboard_slug = %s AND id = %s",
            (slug, event_id),
        )
        if result.rowcount == 0:
            return jsonify({"error": "Evento não encontrado."}), 404
    record_event(
        "evento",
        f"Evento {event_id} removido do painel {DASHBOARDS[slug]['title']}",
        area=current_role(),
        resource=DASHBOARDS[slug]["file"],
    )
    return jsonify({"ok": True})

# === FIM DOS EVENTOS DOS DASHBOARDS ===

@app.route("/api/corrections/<slug>", methods=["GET"])
def listar_correcoes(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial

    with database_connection() as connection:
        rows = connection.execute(
            """SELECT id, trace_key, point_key, series_name, x_label,
                      original_value, corrected_value, note, updated_by_role,
                      updated_at
               FROM dashboard_corrections
               WHERE dashboard_slug = %s
               ORDER BY updated_at DESC, id DESC""",
            (slug,),
        ).fetchall()

    corrections = []
    for row in rows:
        corrections.append({
            "id": row["id"],
            "trace_key": row["trace_key"],
            "point_key": row["point_key"],
            "series_name": row["series_name"],
            "x_label": row["x_label"],
            "original_value": row["original_value"],
            "corrected_value": row["corrected_value"],
            "note": row["note"],
            "updated_by_role": row["updated_by_role"],
            "updated_at": row["updated_at"].isoformat() if row["updated_at"] else None,
        })

    return jsonify({"corrections": corrections, "csrf_token": csrf_value()})


@app.route("/api/corrections/<slug>/verify", methods=["POST"])
def verificar_senha_correcao(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()

    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503

    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta."}), 403
    return jsonify({"ok": True, "message": "Autorização temporária concedida."})


@app.route("/api/corrections/<slug>", methods=["POST"])
def salvar_correcoes(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()

    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503

    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta. As alterações não foram salvas."}), 403

    corrections = payload.get("corrections")
    if not isinstance(corrections, list) or not corrections:
        return jsonify({"error": "Não há alterações pendentes para salvar."}), 400
    if len(corrections) > 300:
        return jsonify({"error": "Limite de 300 pontos por salvamento."}), 400

    role = current_role()
    with database_connection() as connection:
        for item in corrections:
            if not isinstance(item, dict):
                abort(400, description="Formato de correção inválido.")

            trace_key = str(item.get("trace_key", "")).strip()[:500]
            point_key = str(item.get("point_key", "")).strip()[:300]
            series_name = str(item.get("series_name", "")).strip()[:200]
            x_label = str(item.get("x_label", "")).strip()[:200]
            note = str(item.get("note", "")).strip()[:1200]
            original_value = correction_number(item.get("original_value"), "original_value")
            corrected_value = correction_number(item.get("corrected_value"), "corrected_value")

            if not trace_key or not point_key or not series_name or not x_label:
                abort(400, description="A correção precisa identificar a série e o ponto do gráfico.")
            if corrected_value is None and not note:
                abort(400, description="Informe um novo valor ou uma observação.")

            connection.execute(
                """INSERT INTO dashboard_corrections
                   (dashboard_slug, trace_key, point_key, series_name, x_label,
                    original_value, corrected_value, note, updated_by_role,
                    created_at, updated_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
                   ON CONFLICT (dashboard_slug, trace_key, point_key)
                   DO UPDATE SET
                       series_name = EXCLUDED.series_name,
                       x_label = EXCLUDED.x_label,
                       original_value = COALESCE(dashboard_corrections.original_value, EXCLUDED.original_value),
                       corrected_value = COALESCE(EXCLUDED.corrected_value, dashboard_corrections.corrected_value),
                       note = EXCLUDED.note,
                       updated_by_role = EXCLUDED.updated_by_role,
                       updated_at = NOW()""",
                (slug, trace_key, point_key, series_name, x_label,
                 original_value, corrected_value, note, role),
            )

    record_event(
        "correcao",
        f"Correções salvas no painel {DASHBOARDS[slug]['title']}",
        area=role,
        resource=DASHBOARDS[slug]["file"],
    )
    return jsonify({"ok": True, "saved": len(corrections)})


@app.route("/api/corrections/<slug>/<int:correction_id>", methods=["DELETE"])
def excluir_correcao(slug: str, correction_id: int):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()

    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503
    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta. A correção não foi excluída."}), 403

    with database_connection() as connection:
        result = connection.execute(
            "DELETE FROM dashboard_corrections WHERE dashboard_slug = %s AND id = %s",
            (slug, correction_id),
        )
        if result.rowcount == 0:
            return jsonify({"error": "Correção não encontrada."}), 404

    record_event(
        "correcao",
        f"Correção {correction_id} excluída do painel {DASHBOARDS[slug]['title']}",
        area=current_role(),
        resource=DASHBOARDS[slug]["file"],
    )
    return jsonify({"ok": True})


@app.route("/api/corrections/<slug>", methods=["DELETE"])
def restaurar_correcoes(slug: str):
    denial = correction_api_guard(slug)
    if denial is not None:
        return denial
    check_csrf()

    if not CORRECTION_PASSWORD:
        return jsonify({"error": "Configure CORRECTION_PASSWORD nas variáveis de ambiente do Render."}), 503
    payload = request.get_json(silent=True) or {}
    if not correction_password_valid(payload):
        return jsonify({"error": "Senha incorreta. Os dados não foram restaurados."}), 403

    with database_connection() as connection:
        result = connection.execute(
            "DELETE FROM dashboard_corrections WHERE dashboard_slug = %s",
            (slug,),
        )
        deleted = result.rowcount

    record_event(
        "correcao",
        f"Todas as correções foram restauradas no painel {DASHBOARDS[slug]['title']}",
        area=current_role(),
        resource=DASHBOARDS[slug]["file"],
    )
    return jsonify({"ok": True, "deleted": deleted})


@app.route("/rentabilidade")
def rentabilidade():
    """Atalho para abrir diretamente o comparativo geral de Rentabilidade."""
    role = current_role()
    if role is None:
        return redirect(url_for("portal"))
    if role != "administrativa":
        abort(403)
    return redirect(url_for("abrir_dashboard", slug=RENTABILIDADE_COMPARATIVO_SLUG))


@app.route("/dashboards/<slug>")
def abrir_dashboard(slug: str):
    denial = require_dashboard_access(slug)
    if denial is not None:
        return denial
    data = DASHBOARDS[slug]
    record_event("acesso", "Dashboard visualizado", area=current_role(), resource=data["file"])
    return send_from_directory(DASHBOARD_DIR, data["file"])


@app.route("/downloads/<slug>")
def baixar_dashboard(slug: str):
    denial = require_dashboard_access(slug)
    if denial is not None:
        return denial
    data = DASHBOARDS[slug]
    file_path = DASHBOARD_DIR / data["file"]
    if not file_path.is_file():
        abort(404)
    record_event("download", "Download de dashboard iniciado", area=current_role(), resource=data["file"])
    return send_from_directory(
        DASHBOARD_DIR,
        data["file"],
        as_attachment=True,
        download_name=data["file"],
    )


@app.route("/administrativa/monitoramento")
def monitoramento():
    if current_role() != "administrativa":
        if current_role() is None:
            return redirect(url_for("portal"))
        abort(403)

    kind = request.args.get("tipo", "acessos")
    if kind not in {"acessos", "downloads"}:
        kind = "acessos"
    event_type = "download" if kind == "downloads" else "acesso"
    days = request.args.get("dias", "30")
    if days not in {"7", "30", "90", "365", "todos"}:
        days = "30"
    search_text = request.args.get("q", "").strip()[:100]
    record_event("acesso", "Monitoramento de acessos consultado", area="administrativa")
    records = query_events(event_type, days, search_text, limit=500)
    return render_template_string(
        MONITOR_TEMPLATE,
        kind=kind,
        days=days,
        query=search_text,
        records=records,
        stats=get_monitor_stats(),
        csrf_token=csrf_value(),
    )


@app.route("/administrativa/monitoramento/exportar")
def exportar_historico():
    if current_role() != "administrativa":
        if current_role() is None:
            return redirect(url_for("portal"))
        abort(403)

    kind = request.args.get("tipo", "acessos")
    if kind not in {"acessos", "downloads"}:
        kind = "acessos"
    event_type = "download" if kind == "downloads" else "acesso"
    days = request.args.get("dias", "30")
    if days not in {"7", "30", "90", "365", "todos"}:
        days = "30"
    search_text = request.args.get("q", "").strip()[:100]
    rows = query_events(event_type, days, search_text, limit=None)

    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(
        ["Data e horário", "Tipo", "Evento", "Área", "Arquivo/Página", "IP", "Cidade", "Estado/Região", "País", "Navegador/Dispositivo"]
    )
    for row in rows:
        writer.writerow(
            [
                row["local_time"],
                row["event_type"],
                row["event_name"],
                row.get("area") or "",
                row.get("resource") or "",
                row.get("ip") or "",
                row.get("city") or "",
                row.get("region") or "",
                row.get("country") or "",
                row.get("user_agent") or "",
            ]
        )

    csv_bytes = ("\ufeff" + output.getvalue()).encode("utf-8")
    memory_file = io.BytesIO(csv_bytes)
    memory_file.seek(0)
    record_event(
        "acesso",
        "Histórico exportado",
        area="administrativa",
        resource=f"Exportação de {kind} ({len(rows)} registros)",
    )
    return send_file(
        memory_file,
        mimetype="text/csv; charset=utf-8",
        as_attachment=True,
        download_name=f"historico_{kind}_{datetime.now(LOCAL_TIMEZONE).strftime('%Y%m%d_%H%M%S')}.csv",
        max_age=0,
    )


@app.route("/logout", methods=["POST"])
def logout():
    check_csrf()
    record_event("acesso", "Logout realizado", area=current_role())
    session.clear()
    return redirect(url_for("portal"))


# Rotas antigas preservadas, mas agora também exigem login válido.
@app.route("/loja1")
def loja1():
    denial = require_dashboard_access("flv-loja-1")
    if denial is not None:
        return denial
    record_event("acesso", "Dashboard visualizado", area=current_role(), resource=DASHBOARDS["flv-loja-1"]["file"])
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-1"]["file"])


@app.route("/loja2")
def loja2():
    denial = require_dashboard_access("flv-loja-2")
    if denial is not None:
        return denial
    record_event("acesso", "Dashboard visualizado", area=current_role(), resource=DASHBOARDS["flv-loja-2"]["file"])
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-2"]["file"])


@app.route("/loja3")
def loja3():
    denial = require_dashboard_access("flv-loja-3")
    if denial is not None:
        return denial
    record_event("acesso", "Dashboard visualizado", area=current_role(), resource=DASHBOARDS["flv-loja-3"]["file"])
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-3"]["file"])


@app.route("/health")
def health():
    # Endpoint publico de verificacao: expoe somente nomes, tamanhos e hashes dos HTMLs.
    # O monitor local compara estes hashes para confirmar a versao efetivamente implantada.
    import hashlib

    dashboard_versions = {}
    for slug, item in DASHBOARDS.items():
        filename = item.get("file", "")
        file_path = Path(DASHBOARD_DIR) / filename
        if file_path.is_file():
            digest = hashlib.sha256()
            with file_path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            stat = file_path.stat()
            dashboard_versions[slug] = {
                "file": filename,
                "sha256": digest.hexdigest(),
                "size": stat.st_size,
                "available": True,
            }
        else:
            dashboard_versions[slug] = {
                "file": filename,
                "available": False,
            }

    return {"status": "ok", "dashboards": dashboard_versions}, 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
