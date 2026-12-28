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
# Senha independente da nova Área de Compra. Configure no Render como COMPRAS_PASSWORD.
COMPRAS_PASSWORD = os.environ.get("COMPRAS_PASSWORD", "").strip()
CORRECTION_PASSWORD = os.environ.get("CORRECTION_PASSWORD", "").strip()
INTELLIGENCE_API_TOKEN = os.environ.get("INTELLIGENCE_API_TOKEN", "").strip()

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
        "category": 'Estoque',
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
    "movimentacoes-internas": {
        "file": "Movimentações Internas.html",
        "title": "Movimentações Internas",
        "category": "Administrativo",
        "description": "Painel comparativo das movimentações internas e transferências das Lojas 1, 2 e 3, com histórico dos últimos 12 meses.",
        "icon": "🔄",
    },
    "previsao-de-compra-e-venda": {
        "file": "Previsao de Compra e Venda.html",
        "title": "Previsão de Compra e Venda",
        "category": "Administrativo",
        "description": "Previsão mensal de compras e venda / CMV, com histórico e projeção estatística.",
        "icon": "📈",
    },
    "controle-de-embalagens": {
        "file": "Controle de Embalagens.html",
        "title": "Controle de Embalagens",
        "category": "Administrativo",
        "description": "Acompanhamento do consumo, custos e média de sacolas por cupom nas três lojas.",
        "icon": "🛍️",
    },
    "dias-estoque-setores": {
    "file": 'Dias de Estoque - FLV, Padaria e Açougue.html',
    "title": "Dias de Estoque — FLV, Padaria e Açougue",
    "category": "Estoque",
    "description": "Dias de cobertura de estoque exclusivamente de FLV, Padaria e Açougue, comparando as três lojas.",
    "icon": "📦",
},

    "custos-internos": {
        "file": 'Custos Internos.html',
        "title": "Custos Internos",
        "category": "Estoque",
        "description": "Acompanhamento dos custos internos por categoria nas três lojas.",
        "icon": "💰",
    },

    "controle-liberacoes-compradores": {
        "file": 'Controle de Liberações dos Compradores.html',
        "title": 'Controle de Liberações dos Compradores',
        "category": 'Compras',
        "description": 'Acompanhamento das liberações de divergências realizadas pelos compradores, com movimentações e metas mensais.',
        "icon": '🛒',
    },
}

GERENCIA_SLUGS = {
    slug
    for slug, item in DASHBOARDS.items()
    if item["category"] in {"FLV", "Açougue", "Padaria", "Frente de Caixa", "Comparativo", "Trocas"}
}
GERENCIA_SLUGS.add('controle-de-embalagens')
GERENCIA_SLUGS.add('dias-estoque-setores')
ADMIN_SLUGS = set(DASHBOARDS)
# A Área de Compra acessa exclusivamente estes dois painéis.
COMPRAS_SLUGS = {'controle-de-estoque', 'controle-liberacoes-compradores', 'custos-internos', 'gestao-de-troca'}

# Painéis de Rentabilidade: os HTMLs individuais continuam cadastrados e
# publicados, mas somente o comparativo geral aparece como card na Área Administrativa.
RENTABILIDADE_LOJA_SLUGS = {
    "rentabilidade-loja-1",
    "rentabilidade-loja-2",
    "rentabilidade-loja-3",
}
RENTABILIDADE_COMPARATIVO_SLUG = "rentabilidade-comparativo"
RENTABILIDADE_SLUGS = RENTABILIDADE_LOJA_SLUGS | {RENTABILIDADE_COMPARATIVO_SLUG}
CORRECTION_ENABLED_SLUGS = ((({
        'previsao-de-compra-e-venda',
    'movimentacoes-internas','acougue-loja-1', 'acougue-loja-2', 'acougue-loja-3', 'controle-de-estoque', 'entrada-de-trocas', 'flv-loja-1', 'flv-loja-2', 'flv-loja-3', 'gestao-de-troca', 'padaria-loja-1', 'padaria-loja-2', 'padaria-loja-3', 'restaurante', *RENTABILIDADE_SLUGS}) | {'controle-de-embalagens'}) | {'dias-estoque-setores'}) | {'custos-internos'}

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
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--text);background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif}.shell{width:min(1180px,calc(100% - 36px));margin:auto;padding:30px 0 48px}.top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}.brand{font-size:12px;font-weight:800;letter-spacing:.13em;color:var(--accent)}.muted{color:var(--muted)}h1{font-size:clamp(26px,4vw,38px);margin:10px 0}.sub{color:var(--muted);line-height:1.6}.actions{display:flex;gap:10px;align-items:center}.link,.logout,.presentation-link{border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:#d5e4f2;background:#101d30;text-decoration:none;font-size:12px}.logout{cursor:pointer}.presentation-link{display:inline-flex;align-items:center;gap:7px;border-color:#43d3c288;background:linear-gradient(120deg,#17445a,#123044);color:#dffff9;font-weight:800;box-shadow:0 5px 18px #0002}.presentation-link:hover{border-color:var(--accent);transform:translateY(-1px)}.toolbar{display:flex;justify-content:space-between;gap:14px;align-items:center;flex-wrap:wrap;margin:28px 0 14px}.search{width:min(330px,100%);padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:#0d1a2b;color:var(--text)}.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}.filter{border:1px solid var(--line);border-radius:99px;padding:8px 12px;color:#c0d0df;background:#0d1a2b;cursor:pointer;font-size:12px}.filter.active{background:var(--accent);border-color:var(--accent);color:#06151b}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.card{min-height:190px;display:flex;flex-direction:column;text-decoration:none;color:var(--text);padding:18px;border:1px solid var(--line);border-radius:17px;background:linear-gradient(145deg,#122238,#0c192a)}.card:hover{border-color:#43d3c288;transform:translateY(-2px)}.head{display:flex;justify-content:space-between;align-items:center}.icon{font-size:22px}.tag{font-size:10px;color:#91dbd1;background:#43d3c21a;padding:6px 9px;border-radius:99px}.card h2{font-size:16px;margin:18px 0 7px}.card p{font-size:12px;color:var(--muted);line-height:1.5;margin:0}.updated{display:flex;align-items:center;gap:6px;margin-top:12px;color:#91a9bf;font-size:11px;line-height:1.4}.updated .clock{font-size:12px}.card-actions{display:flex;gap:16px;flex-wrap:wrap;margin-top:auto;padding-top:15px}.open,.download{color:#a6e8de;font-size:12px;font-weight:700;text-decoration:none}.download{color:#b9c9db}.empty{display:none;color:var(--muted);padding:24px;text-align:center}.foot{margin-top:28px;color:#71869d;font-size:11px}.monitor-link{display:flex;align-items:center;justify-content:space-between;gap:18px;padding:18px 20px;margin:24px 0 8px;border:1px solid #43d3c255;border-radius:15px;background:linear-gradient(110deg,#123447,#102238);color:var(--text);text-decoration:none}.monitor-link strong{display:block;margin-bottom:5px}.monitor-link span{font-size:12px;color:#a9c0d2;line-height:1.5}.monitor-link .arrow{font-size:22px;color:var(--accent)}.module-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;margin:20px 0}.module-card{display:flex;justify-content:space-between;align-items:center;gap:14px;padding:17px 19px;border:1px solid var(--line);border-radius:15px;background:linear-gradient(120deg,#122b40,#101d30);color:var(--text);text-decoration:none}.module-card:hover{border-color:#43d3c288;transform:translateY(-1px)}.module-card strong{display:block;margin-bottom:5px}.module-card span{font-size:12px;color:#a9c0d2;line-height:1.5}.module-card .module-count{font-size:22px;font-weight:800;color:#baf5ed;white-space:nowrap}.module-card.alerts{border-color:#e7a94b55}.module-card.alerts .module-count{color:#ffd28a}@media(max-width:850px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:560px){.grid{grid-template-columns:1fr}.shell{width:calc(100% - 26px)}.actions{width:100%;justify-content:space-between}.monitor-link{align-items:flex-start}}
</style></head><body><main class="shell"><header class="top"><div><div class="brand">SUPERMERCADO FIGURA • CENTRAL DE INDICADORES</div><h1>{{ area_title }}</h1><div class="sub">{{ area_description }}</div></div><div class="actions">{% if monitoring_enabled %}<a class="presentation-link" href="{{ url_for('apresentacao') }}">▣ &nbsp; APRESENTAÇÃO</a>{% endif %}<a class="link" href="/">Portal inicial</a><form method="post" action="/logout"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="logout" type="submit">Sair</button></form></div></header>
{% if monitoring_enabled %}<a class="monitor-link" href="{{ url_for('monitoramento') }}"><div><strong>◷ &nbsp; MONITORAMENTO DE ACESSOS E DOWNLOADS</strong><span>Consulte quem acessou, quais dashboards foram visualizados ou baixados, horários, IPs e localização aproximada quando habilitada.</span></div><span class="arrow">→</span></a>{% endif %}
<section class="module-grid">
<a class="module-card alerts" href="{{ url_for('central_alertas') }}"><div><strong>🔔 CENTRAL DE ALERTAS</strong><span>Ocorrências, prioridades, reconhecimento e acompanhamento.</span></div><div class="module-count">{{ alert_stats.open }}</div></a>
<a class="module-card" href="{{ url_for('planos_de_acao') }}"><div><strong>✓ PLANO DE AÇÃO</strong><span>Responsáveis, prazos, andamento e conclusão das ações.</span></div><div class="module-count">{{ plan_stats.open }}</div></a>
</section>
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
        connection.execute(
            """CREATE TABLE IF NOT EXISTS portal_alerts (
                id BIGSERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                severity TEXT NOT NULL DEFAULT 'media',
                status TEXT NOT NULL DEFAULT 'aberto',
                visibility TEXT NOT NULL DEFAULT 'ambas',
                store TEXT NOT NULL DEFAULT 'Todas',
                sector TEXT NOT NULL DEFAULT 'Geral',
                dashboard_slug TEXT,
                due_date DATE,
                requires_action BOOLEAN NOT NULL DEFAULT FALSE,
                created_by_role TEXT,
                updated_by_role TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                resolved_at TIMESTAMPTZ
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_portal_alerts_visibility_status ON portal_alerts(visibility, status, created_at DESC)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_portal_alerts_due_date ON portal_alerts(due_date)"
        )
        # Chave exclusiva dos alertas automáticos. Alertas manuais permanecem
        # com source_key NULL e não são afetados pelo índice parcial.
        connection.execute(
            "ALTER TABLE portal_alerts ADD COLUMN IF NOT EXISTS source_key TEXT"
        )
        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS ux_portal_alerts_source_key "
            "ON portal_alerts(source_key) WHERE source_key IS NOT NULL"
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS portal_alert_acknowledgements (
                alert_id BIGINT NOT NULL REFERENCES portal_alerts(id) ON DELETE CASCADE,
                role TEXT NOT NULL,
                acknowledged_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (alert_id, role)
            )"""
        )
        connection.execute(
            """CREATE TABLE IF NOT EXISTS portal_action_plans (
                id BIGSERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                problem TEXT NOT NULL DEFAULT '',
                action TEXT NOT NULL,
                owner TEXT NOT NULL DEFAULT '',
                due_date DATE,
                priority TEXT NOT NULL DEFAULT 'media',
                status TEXT NOT NULL DEFAULT 'planejado',
                visibility TEXT NOT NULL DEFAULT 'ambas',
                store TEXT NOT NULL DEFAULT 'Todas',
                sector TEXT NOT NULL DEFAULT 'Geral',
                dashboard_slug TEXT,
                related_alert_id BIGINT REFERENCES portal_alerts(id) ON DELETE SET NULL,
                completion_notes TEXT NOT NULL DEFAULT '',
                created_by_role TEXT,
                updated_by_role TEXT,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                completed_at TIMESTAMPTZ
            )"""
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_portal_action_plans_visibility_status ON portal_action_plans(visibility, status, due_date)"
        )

initialize_database()


def current_role() -> str | None:
    role = session.get("role")
    return role if role in {"gerencia", "administrativa", "compras"} else None


def require_dashboard_access(slug: str):
    role = current_role()
    if role is None:
        return redirect(url_for("portal"))
    if slug not in DASHBOARDS:
        abort(404)
    if role == "gerencia" and slug not in GERENCIA_SLUGS:
        abort(403)
    if role == "compras" and slug not in COMPRAS_SLUGS:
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
    elif role == "compras":
        slugs = COMPRAS_SLUGS
        title = "ÁREA DE COMPRA"
        description = "Acesso ao Controle de Estoque, Gestão de Trocas, Central de Alertas e Planos de Ação."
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
    alert_stats, plan_stats = management_module_stats(role)
    return render_template_string(
        AREA_TEMPLATE,
        area_title=title,
        area_description=description,
        dashboards=items,
        categories=categories,
        monitoring_enabled=(role == "administrativa"),
        alert_stats=alert_stats,
        plan_stats=plan_stats,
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
    if area not in {"gerencia", "administrativa", "compras"}:
        abort(404)

    if area == "compras" and not COMPRAS_PASSWORD:
        abort(503, description="A Área de Compra ainda não está ativada. Configure a variável COMPRAS_PASSWORD nas Environment Variables do Render.")

    if current_role() == area and request.method == "GET":
        return redirect(url_for("area", area=area))

    area_details = {
        "gerencia": (
            "ÁREA GERÊNCIA",
            "Acesse os gráficos de FLV, Açougue, Padaria, Frente de Caixa e Entrada de Trocas.",
        ),
        "administrativa": (
            "ÁREA ADMINISTRATIVA",
            "Acesse todos os gráficos publicados no portal do Supermercado Figura.",
        ),
        "compras": (
            "ÁREA DE COMPRA",
            "Acesse Controle de Estoque, Gestão de Trocas, Central de Alertas e Planos de Ação.",
        ),
    }
    title, description = area_details[area]

    if request.method == "POST":
        check_csrf()
        key = (client_ip() or "desconhecido", area)
        failures, locked_until = LOGIN_FAILURES.get(key, (0, 0.0))
        now = time.time()
        if locked_until > now:
            abort(429, description="Muitas tentativas. Aguarde alguns minutos e tente novamente.")

        expected_password = {
            "gerencia": GERENCIA_PASSWORD,
            "administrativa": ADMIN_PASSWORD,
            "compras": COMPRAS_PASSWORD,
        }[area]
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
    if area not in {"gerencia", "administrativa", "compras"}:
        abort(404)
    if role != area:
        abort(403)
    record_event("acesso", f"Área {area.title()} aberta", area=area)
    return render_area(role)



# === CENTRAL DE ALERTAS E PLANO DE AÇÃO — SUPERMERCADO FIGURA ===
ALERT_SEVERITIES = {"critica", "alta", "media", "baixa"}
ALERT_STATUSES = {"aberto", "em_andamento", "resolvido", "arquivado"}
PLAN_PRIORITIES = {"alta", "media", "baixa"}
PLAN_STATUSES = {"planejado", "em_andamento", "aguardando", "concluido", "cancelado"}
MANAGEMENT_SCOPES = {"gerencia", "administrativa", "compras", "ambas"}
MANAGEMENT_STORES = {"Todas", "Loja 1", "Loja 2", "Loja 3"}
MANAGEMENT_SECTORS = {
    "Geral", "FLV", "Açougue", "Padaria", "Frente de Caixa", "Estoque",
    "Trocas", "Restaurante", "Rentabilidade", "Administrativo"
}

MANAGEMENT_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ page_title }} — Supermercado Figura</title>
<style>
:root{color-scheme:dark;--bg:#07111f;--panel:#101d30;--line:rgba(180,205,230,.15);--text:#edf4fb;--muted:#9aadc2;--accent:#43d3c2}
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--text);background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif}.shell{width:min(1280px,calc(100% - 36px));margin:auto;padding:28px 0 48px}.top{display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap}.brand{font-size:12px;font-weight:800;letter-spacing:.13em;color:var(--accent)}h1{font-size:clamp(26px,4vw,38px);margin:9px 0}.sub{color:var(--muted);line-height:1.55}.actions,.tabs,.inline-actions{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.link,.logout,.tab,.btn{border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:#d5e4f2;background:#101d30;text-decoration:none;font-size:12px;cursor:pointer}.logout{cursor:pointer}.tab.active,.btn.primary{background:var(--accent);border-color:var(--accent);color:#06151b;font-weight:800}.tabs{margin:22px 0 16px}.stats{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:11px;margin:18px 0}.stat,.panel,.record{border:1px solid var(--line);border-radius:15px;background:linear-gradient(145deg,#122238,#0c192a)}.stat{padding:15px}.stat-label{font-size:12px;color:var(--muted)}.stat-value{font-size:26px;font-weight:800;margin-top:6px}.panel{padding:18px;margin:16px 0}.panel h2{font-size:17px;margin:0 0 13px}.form-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}.field{display:flex;flex-direction:column;gap:6px}.field.full{grid-column:1/-1}.field label{font-size:12px;color:#bdcddd}.field input,.field select,.field textarea,.filters input,.filters select{width:100%;padding:11px 12px;border:1px solid var(--line);border-radius:9px;background:#091827;color:var(--text);font:inherit;font-size:13px}.field textarea{min-height:85px;resize:vertical}.check{display:flex;align-items:center;gap:9px;font-size:12px;color:#c5d4e2}.filters{display:flex;gap:9px;align-items:center;flex-wrap:wrap;padding:13px;border:1px solid var(--line);border-radius:13px;background:#0e1b2c;margin:16px 0}.filters input{width:min(250px,100%)}.filters select{width:auto;min-width:140px}.record-list{display:grid;gap:12px}.record{padding:17px}.record-top{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}.record h3{font-size:16px;margin:0 0 7px}.muted{color:var(--muted);font-size:12px;line-height:1.55}.description{white-space:pre-wrap;color:#d6e2ed;font-size:13px;line-height:1.6;margin:12px 0}.pills{display:flex;gap:6px;flex-wrap:wrap}.pill{display:inline-flex;align-items:center;padding:5px 9px;border-radius:99px;background:#26364a;color:#d3e3ef;font-size:10px;font-weight:700}.pill.critica,.pill.alta,.pill.overdue{background:#592c32;color:#ffd1d1}.pill.media,.pill.em_andamento,.pill.aguardando{background:#574327;color:#ffe0a8}.pill.baixa,.pill.resolvido,.pill.concluido{background:#1e4b43;color:#c2f5e9}.pill.arquivado,.pill.cancelado{background:#344154;color:#ced9e4}.record-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-top:13px;padding-top:12px;border-top:1px solid var(--line)}.record-actions form{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.record-actions select,.record-actions input,.record-actions textarea{padding:8px 9px;border:1px solid var(--line);border-radius:8px;background:#091827;color:var(--text);font-size:12px}.record-actions textarea{min-width:230px;min-height:38px}.btn.small{padding:8px 10px}.btn.danger{border-color:#a84b55;color:#ffc4c9;background:#411f28}.empty{padding:30px;text-align:center;color:var(--muted);border:1px dashed var(--line);border-radius:13px}.note{margin-top:16px;padding:12px 14px;border:1px solid var(--line);border-radius:11px;color:#9eb2c7;font-size:11px;line-height:1.6}details summary{cursor:pointer;color:#b8eee6;font-weight:800;font-size:13px}details[open] summary{margin-bottom:15px}.foot{margin-top:24px;color:#71869d;font-size:11px}
@media(max-width:800px){.stats{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:580px){.shell{width:calc(100% - 24px)}.form-grid{grid-template-columns:1fr}.field.full{grid-column:auto}.record-actions form{width:100%}.filters>*{width:100%!important}.tabs{display:grid;grid-template-columns:1fr 1fr}.tab{text-align:center}}
</style></head><body><main class="shell">
<header class="top"><div><div class="brand">SUPERMERCADO FIGURA • {{ area_label }}</div><h1>{{ page_title }}</h1><div class="sub">{{ page_description }}</div></div><div class="actions"><a class="link" href="{{ url_for('area', area=role) }}">← Voltar à área</a><form method="post" action="{{ url_for('logout') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="logout" type="submit">Sair</button></form></div></header>
<nav class="tabs"><a class="tab {{ 'active' if mode == 'alerts' else '' }}" href="{{ url_for('central_alertas') }}">🔔 Central de Alertas</a><a class="tab {{ 'active' if mode == 'plans' else '' }}" href="{{ url_for('planos_de_acao') }}">✓ Plano de Ação</a></nav>
{% for message in get_flashed_messages() %}<div class="note">{{ message }}</div>{% endfor %}
<section class="stats"><div class="stat"><div class="stat-label">Alertas abertos</div><div class="stat-value">{{ stats.alerts_open }}</div></div><div class="stat"><div class="stat-label">Alertas críticos / altos</div><div class="stat-value">{{ stats.alerts_urgent }}</div></div><div class="stat"><div class="stat-label">Planos em andamento</div><div class="stat-value">{{ stats.plans_in_progress }}</div></div><div class="stat"><div class="stat-label">Planos vencidos</div><div class="stat-value">{{ stats.plans_overdue }}</div></div></section>
{% if mode == 'alerts' %}
<section class="panel"><details><summary>＋ Registrar novo alerta</summary><form method="post" action="{{ url_for('criar_alerta') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><div class="form-grid">
<div class="field"><label for="a-title">Título do alerta *</label><input id="a-title" name="title" maxlength="140" required placeholder="Ex.: Perda acima da meta no setor"></div>
<div class="field"><label for="a-severity">Prioridade *</label><select id="a-severity" name="severity"><option value="baixa">Baixa</option><option value="media" selected>Média</option><option value="alta">Alta</option><option value="critica">Crítica</option></select></div>
<div class="field"><label for="a-sector">Setor</label><select id="a-sector" name="sector">{% for value in sectors %}<option>{{ value }}</option>{% endfor %}</select></div>
<div class="field"><label for="a-store">Loja</label><select id="a-store" name="store">{% for value in stores %}<option>{{ value }}</option>{% endfor %}</select></div>
<div class="field"><label for="a-dashboard">Dashboard relacionado</label><select id="a-dashboard" name="dashboard_slug"><option value="">Não vincular</option>{% for item in dashboards %}<option value="{{ item.slug }}">{{ item.title }}</option>{% endfor %}</select></div>
<div class="field"><label for="a-due">Prazo / data para retorno</label><input id="a-due" name="due_date" type="date"></div>
{% if role == 'administrativa' %}<div class="field"><label for="a-visibility">Quem poderá visualizar</label><select id="a-visibility" name="visibility"><option value="ambas">Gerencial e Administrativa</option><option value="gerencia">Somente Gerencial</option><option value="administrativa">Somente Administrativa</option><option value="compras">Somente Área de Compra</option></select></div>{% elif role == 'compras' %}<input type="hidden" name="visibility" value="compras"><div class="field"><label>Visibilidade</label><input value="Área de Compra" disabled></div>{% else %}<input type="hidden" name="visibility" value="gerencia"><div class="field"><label>Visibilidade</label><input value="Área Gerencial" disabled></div>{% endif %}
<div class="field full"><label for="a-description">Descrição / situação identificada</label><textarea id="a-description" name="description" maxlength="3000" placeholder="Descreva o que aconteceu, onde e qual indicador merece atenção."></textarea></div>
<div class="field full"><label class="check"><input type="checkbox" name="requires_action" value="1"> Este alerta precisa gerar um plano de ação.</label></div>
<div class="field full"><button class="btn primary" type="submit">Registrar alerta</button></div></div></form></details></section>
<form class="filters" method="get"><input name="q" value="{{ filters.q }}" placeholder="Pesquisar alerta, setor, loja..."><select name="status"><option value="todos">Todos os status</option>{% for value,label in alert_status_labels.items() %}<option value="{{ value }}" {{ 'selected' if filters.status == value else '' }}>{{ label }}</option>{% endfor %}</select><select name="severity"><option value="todas">Todas as prioridades</option>{% for value,label in severity_labels.items() %}<option value="{{ value }}" {{ 'selected' if filters.severity == value else '' }}>{{ label }}</option>{% endfor %}</select><button class="btn" type="submit">Filtrar</button><a class="link" href="{{ url_for('central_alertas') }}">Limpar</a></form>
<section class="record-list">{% for alert in alerts %}<article class="record"><div class="record-top"><div><h3>{{ alert.title }}</h3><div class="muted">{{ alert.created_at_local }} • {{ alert.store }} • {{ alert.sector }}{% if alert.dashboard_title %} • {{ alert.dashboard_title }}{% endif %}</div></div><div class="pills"><span class="pill {{ alert.severity }}">{{ severity_labels[alert.severity] }}</span><span class="pill {{ alert.status }}">{{ alert_status_labels[alert.status] }}</span><span class="pill">{{ scope_labels[alert.visibility] }}</span>{% if alert.overdue %}<span class="pill overdue">Prazo vencido</span>{% endif %}</div></div>
{% if alert.description %}<div class="description">{{ alert.description }}</div>{% endif %}
<div class="muted">Criado pela área {{ role_labels.get(alert.created_by_role, 'não identificada') }}{% if alert.due_date_label %} • Prazo: {{ alert.due_date_label }}{% endif %}{% if alert.requires_action %} • Requer plano de ação{% endif %} • Reconhecimento nesta área: {{ 'Sim' if alert.acknowledged else 'Não' }}</div>
<div class="record-actions">{% if not alert.acknowledged %}<form method="post" action="{{ url_for('reconhecer_alerta', alert_id=alert.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn small" type="submit">Marcar como ciente</button></form>{% endif %}<a class="link" href="{{ url_for('planos_de_acao', alerta=alert.id) }}">Criar plano de ação</a><form method="post" action="{{ url_for('atualizar_status_alerta', alert_id=alert.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><select name="status">{% for value,label in alert_status_labels.items() %}{% if role == 'administrativa' or value != 'arquivado' %}<option value="{{ value }}" {{ 'selected' if alert.status == value else '' }}>{{ label }}</option>{% endif %}{% endfor %}</select><button class="btn small" type="submit">Atualizar status</button></form>{% if role == 'administrativa' %}<form method="post" action="{{ url_for('excluir_alerta', alert_id=alert.id) }}" onsubmit="return confirm('Excluir este alerta? Esta ação não pode ser desfeita.');"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn small danger" type="submit">Excluir</button></form>{% endif %}</div></article>{% else %}<div class="empty">Nenhum alerta encontrado para os filtros selecionados.</div>{% endfor %}</section>
{% else %}
<section class="panel"><details open><summary>＋ Registrar novo plano de ação</summary><form method="post" action="{{ url_for('criar_plano_acao') }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><div class="form-grid">
<div class="field"><label for="p-title">Título da ação *</label><input id="p-title" name="title" maxlength="140" required placeholder="Ex.: Reduzir perdas de FLV"></div>
<div class="field"><label for="p-owner">Responsável</label><input id="p-owner" name="owner" maxlength="120" placeholder="Nome ou função responsável"></div>
<div class="field"><label for="p-priority">Prioridade</label><select id="p-priority" name="priority"><option value="media" selected>Média</option><option value="alta">Alta</option><option value="baixa">Baixa</option></select></div>
<div class="field"><label for="p-due">Prazo para conclusão</label><input id="p-due" name="due_date" type="date"></div>
<div class="field"><label for="p-sector">Setor</label><select id="p-sector" name="sector">{% for value in sectors %}<option>{{ value }}</option>{% endfor %}</select></div>
<div class="field"><label for="p-store">Loja</label><select id="p-store" name="store">{% for value in stores %}<option>{{ value }}</option>{% endfor %}</select></div>
<div class="field"><label for="p-dashboard">Dashboard relacionado</label><select id="p-dashboard" name="dashboard_slug"><option value="">Não vincular</option>{% for item in dashboards %}<option value="{{ item.slug }}">{{ item.title }}</option>{% endfor %}</select></div>
<div class="field"><label for="p-alert">Alerta relacionado</label><select id="p-alert" name="related_alert_id"><option value="">Nenhum</option>{% for item in alert_options %}<option value="{{ item.id }}" {{ 'selected' if selected_alert_id == item.id else '' }}>{{ item.title }}</option>{% endfor %}</select></div>
{% if role == 'administrativa' %}<div class="field"><label for="p-visibility">Quem poderá visualizar</label><select id="p-visibility" name="visibility"><option value="ambas">Gerencial e Administrativa</option><option value="gerencia">Somente Gerencial</option><option value="administrativa">Somente Administrativa</option><option value="compras">Somente Área de Compra</option></select></div>{% elif role == 'compras' %}<input type="hidden" name="visibility" value="compras"><div class="field"><label>Visibilidade</label><input value="Área de Compra" disabled></div>{% else %}<input type="hidden" name="visibility" value="gerencia"><div class="field"><label>Visibilidade</label><input value="Área Gerencial" disabled></div>{% endif %}
<div class="field full"><label for="p-problem">Problema / causa identificada</label><textarea id="p-problem" name="problem" maxlength="3000" placeholder="Descreva o problema ou a causa que será tratada."></textarea></div>
<div class="field full"><label for="p-action">Ação que será executada *</label><textarea id="p-action" name="action" maxlength="3000" required placeholder="Descreva o que será feito para corrigir ou prevenir o problema."></textarea></div>
<div class="field full"><button class="btn primary" type="submit">Cadastrar plano de ação</button></div></div></form></details></section>
<form class="filters" method="get"><select name="status"><option value="todos">Todos os status</option>{% for value,label in plan_status_labels.items() %}<option value="{{ value }}" {{ 'selected' if filters.status == value else '' }}>{{ label }}</option>{% endfor %}</select><select name="priority"><option value="todas">Todas as prioridades</option>{% for value,label in severity_labels.items() if value in ['alta','media','baixa'] %}<option value="{{ value }}" {{ 'selected' if filters.priority == value else '' }}>{{ label }}</option>{% endfor %}</select><input name="q" value="{{ filters.q }}" placeholder="Pesquisar plano, responsável..."><button class="btn" type="submit">Filtrar</button><a class="link" href="{{ url_for('planos_de_acao') }}">Limpar</a></form>
<section class="record-list">{% for plan in plans %}<article class="record"><div class="record-top"><div><h3>{{ plan.title }}</h3><div class="muted">{{ plan.store }} • {{ plan.sector }}{% if plan.dashboard_title %} • {{ plan.dashboard_title }}{% endif %}{% if plan.alert_title %} • Alerta: {{ plan.alert_title }}{% endif %}</div></div><div class="pills"><span class="pill {{ plan.priority }}">Prioridade {{ severity_labels[plan.priority] }}</span><span class="pill {{ plan.status }}">{{ plan_status_labels[plan.status] }}</span><span class="pill">{{ scope_labels[plan.visibility] }}</span>{% if plan.overdue %}<span class="pill overdue">Atrasado</span>{% endif %}</div></div>
{% if plan.problem %}<div class="description"><strong>Problema:</strong> {{ plan.problem }}</div>{% endif %}<div class="description"><strong>Ação:</strong> {{ plan.action }}</div><div class="muted">Responsável: {{ plan.owner or 'Não definido' }} • Prazo: {{ plan.due_date_label or 'Não definido' }} • Criado em {{ plan.created_at_local }}</div>
<form class="record-actions" method="post" action="{{ url_for('atualizar_plano_acao', plan_id=plan.id) }}"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><label class="muted">Status <select name="status">{% for value,label in plan_status_labels.items() %}<option value="{{ value }}" {{ 'selected' if plan.status == value else '' }}>{{ label }}</option>{% endfor %}</select></label><label class="muted">Responsável <input name="owner" value="{{ plan.owner }}" maxlength="120"></label><label class="muted">Prazo <input name="due_date" type="date" value="{{ plan.due_date_iso }}"></label><label class="muted">Observação de andamento <input name="completion_notes" value="{{ plan.completion_notes }}" maxlength="1200" placeholder="Atualização / resultado"></label><button class="btn small primary" type="submit">Salvar atualização</button></form>
{% if role == 'administrativa' %}<div class="record-actions"><form method="post" action="{{ url_for('excluir_plano_acao', plan_id=plan.id) }}" onsubmit="return confirm('Excluir este plano de ação?');"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="btn small danger" type="submit">Excluir plano</button></form></div>{% endif %}</article>{% else %}<div class="empty">Nenhum plano de ação encontrado para os filtros selecionados.</div>{% endfor %}</section>
{% endif %}
<div class="note">Os registros são compartilhados pelo banco do Portal. A Área Gerencial visualiza itens destinados à Gerência e itens compartilhados; a Área de Compra visualiza os itens destinados a Compras; a Área Administrativa possui visão completa. A Inteligência de Gestão continua gerando prévias e alertas locais: a publicação no Portal, a alteração de status e a criação de planos de ação dependem de ação autorizada pelo usuário.</div><footer class="foot">Supermercado Figura • {{ page_title }} • Acesso restrito</footer></main></body></html>"""


def management_visible_scopes(role: str) -> tuple[str, ...]:
    if role == "gerencia":
        return ("gerencia", "ambas")
    if role == "compras":
        return ("compras",)
    return ("gerencia", "administrativa", "compras", "ambas")


def management_module_stats(role: str) -> tuple[dict, dict]:
    scopes = management_visible_scopes(role)
    placeholders = ",".join(["%s"] * len(scopes))
    with database_connection() as connection:
        alert = connection.execute(
            f"""SELECT
                COUNT(*) FILTER (WHERE status IN ('aberto','em_andamento')) AS open_count,
                COUNT(*) FILTER (WHERE severity IN ('critica','alta') AND status IN ('aberto','em_andamento')) AS urgent_count
                FROM portal_alerts WHERE visibility IN ({placeholders})""",
            scopes,
        ).fetchone()
        plan = connection.execute(
            f"""SELECT
                COUNT(*) FILTER (WHERE status IN ('planejado','em_andamento','aguardando')) AS open_count,
                COUNT(*) FILTER (WHERE status='em_andamento') AS in_progress_count,
                COUNT(*) FILTER (WHERE due_date < (NOW() AT TIME ZONE 'America/Sao_Paulo')::date AND status NOT IN ('concluido','cancelado')) AS overdue_count
                FROM portal_action_plans WHERE visibility IN ({placeholders})""",
            scopes,
        ).fetchone()
    return (
        {"open": int(alert["open_count"] or 0), "urgent": int(alert["urgent_count"] or 0)},
        {"open": int(plan["open_count"] or 0), "in_progress": int(plan["in_progress_count"] or 0), "overdue": int(plan["overdue_count"] or 0)},
    )


def management_page_stats(role: str) -> dict:
    alert_stats, plan_stats = management_module_stats(role)
    return {
        "alerts_open": alert_stats["open"],
        "alerts_urgent": alert_stats["urgent"],
        "plans_in_progress": plan_stats["in_progress"],
        "plans_overdue": plan_stats["overdue"],
    }


def management_access_role():
    role = current_role()
    if role is None:
        return None
    return role


def is_scope_visible(role: str, visibility: str) -> bool:
    return visibility in management_visible_scopes(role)


def validate_dashboard_scope(slug: str, role: str) -> str | None:
    slug = (slug or "").strip()
    if not slug:
        return None
    if slug not in DASHBOARDS:
        abort(400, description="Dashboard relacionado inválido.")
    if role == "gerencia" and slug not in GERENCIA_SLUGS:
        abort(403)
    if role == "compras" and slug not in COMPRAS_SLUGS:
        abort(403)
    return slug


def parse_optional_date(value: str):
    value = (value or "").strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        abort(400, description="Informe uma data válida.")


def management_dashboard_choices(role: str) -> list[dict]:
    allowed = GERENCIA_SLUGS if role == "gerencia" else COMPRAS_SLUGS if role == "compras" else ADMIN_SLUGS
    return [
        {"slug": slug, "title": value["title"]}
        for slug, value in DASHBOARDS.items()
        if slug in allowed and slug not in RENTABILIDADE_LOJA_SLUGS
    ]


def list_visible_alerts(role: str, status: str = "todos", severity: str = "todas", query: str = "", limit: int = 300) -> list[dict]:
    scopes = management_visible_scopes(role)
    placeholders = ",".join(["%s"] * len(scopes))
    conditions = [f"a.visibility IN ({placeholders})"]
    params: list = list(scopes)
    if status in ALERT_STATUSES:
        conditions.append("a.status = %s")
        params.append(status)
    if severity in ALERT_SEVERITIES:
        conditions.append("a.severity = %s")
        params.append(severity)
    if query:
        conditions.append("(a.title ILIKE %s OR a.description ILIKE %s OR a.sector ILIKE %s OR a.store ILIKE %s)")
        term = f"%{query}%"
        params.extend([term, term, term, term])
    params.append(limit)
    with database_connection() as connection:
        rows = connection.execute(
            f"""SELECT a.*,
                       ack.acknowledged_at IS NOT NULL AS acknowledged
                FROM portal_alerts a
                LEFT JOIN portal_alert_acknowledgements ack ON ack.alert_id=a.id AND ack.role=%s
                WHERE {' AND '.join(conditions)}
                ORDER BY CASE a.severity WHEN 'critica' THEN 1 WHEN 'alta' THEN 2 WHEN 'media' THEN 3 ELSE 4 END,
                         CASE a.status WHEN 'aberto' THEN 1 WHEN 'em_andamento' THEN 2 WHEN 'resolvido' THEN 3 ELSE 4 END,
                         a.created_at DESC LIMIT %s""",
            [role, *params],
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["dashboard_title"] = DASHBOARDS.get(item.get("dashboard_slug"), {}).get("title") if item.get("dashboard_slug") else None
        item["created_at_local"] = localize_timestamp(item.get("created_at"))
        item["due_date_label"] = item["due_date"].strftime("%d/%m/%Y") if item.get("due_date") else None
        item["overdue"] = bool(item.get("due_date") and item["due_date"] < datetime.now(LOCAL_TIMEZONE).date() and item.get("status") not in {"resolvido", "arquivado"})
        result.append(item)
    return result


def list_visible_action_plans(role: str, status: str = "todos", priority: str = "todas", query: str = "", limit: int = 300) -> list[dict]:
    scopes = management_visible_scopes(role)
    placeholders = ",".join(["%s"] * len(scopes))
    conditions = [f"p.visibility IN ({placeholders})"]
    params: list = list(scopes)
    if status in PLAN_STATUSES:
        conditions.append("p.status = %s")
        params.append(status)
    if priority in PLAN_PRIORITIES:
        conditions.append("p.priority = %s")
        params.append(priority)
    if query:
        conditions.append("(p.title ILIKE %s OR p.problem ILIKE %s OR p.action ILIKE %s OR p.owner ILIKE %s OR p.sector ILIKE %s)")
        term = f"%{query}%"
        params.extend([term, term, term, term, term])
    params.append(limit)
    with database_connection() as connection:
        rows = connection.execute(
            f"""SELECT p.*, a.title AS alert_title
                FROM portal_action_plans p
                LEFT JOIN portal_alerts a ON a.id=p.related_alert_id AND a.visibility IN ({placeholders})
                WHERE {' AND '.join(conditions)}
                ORDER BY CASE p.status WHEN 'em_andamento' THEN 1 WHEN 'planejado' THEN 2 WHEN 'aguardando' THEN 3 ELSE 4 END,
                         CASE p.priority WHEN 'alta' THEN 1 WHEN 'media' THEN 2 ELSE 3 END,
                         p.due_date NULLS LAST, p.created_at DESC LIMIT %s""",
            [*scopes, *params],
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["dashboard_title"] = DASHBOARDS.get(item.get("dashboard_slug"), {}).get("title") if item.get("dashboard_slug") else None
        item["created_at_local"] = localize_timestamp(item.get("created_at"))
        item["due_date_label"] = item["due_date"].strftime("%d/%m/%Y") if item.get("due_date") else None
        item["due_date_iso"] = item["due_date"].isoformat() if item.get("due_date") else ""
        item["overdue"] = bool(item.get("due_date") and item["due_date"] < datetime.now(LOCAL_TIMEZONE).date() and item.get("status") not in {"concluido", "cancelado"})
        result.append(item)
    return result


def render_management_page(mode: str):
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    stats = management_page_stats(role)
    common = {
        "mode": mode,
        "role": role,
        "area_label": {"gerencia": "ÁREA GERENCIAL", "administrativa": "ÁREA ADMINISTRATIVA", "compras": "ÁREA DE COMPRA"}[role],
        "page_title": "Central de Alertas" if mode == "alerts" else "Plano de Ação",
        "page_description": (
            "Registre situações que precisam de atenção, acompanhe prioridades e marque o reconhecimento dos alertas."
            if mode == "alerts" else
            "Transforme problemas em ações acompanhadas, com responsáveis, prazos e registro de andamento."
        ),
        "stats": stats,
        "csrf_token": csrf_value(),
        "dashboards": management_dashboard_choices(role),
        "sectors": sorted(MANAGEMENT_SECTORS),
        "stores": ["Todas", "Loja 1", "Loja 2", "Loja 3"],
        "scope_labels": {"gerencia": "Gerencial", "administrativa": "Administrativa", "compras": "Área de Compra", "ambas": "Gerencial e Administrativa"},
        "role_labels": {"gerencia": "Gerencial", "administrativa": "Administrativa", "compras": "Área de Compra"},
        "severity_labels": {"critica": "Crítica", "alta": "Alta", "media": "Média", "baixa": "Baixa"},
        "alert_status_labels": {"aberto": "Aberto", "em_andamento": "Em andamento", "resolvido": "Resolvido", "arquivado": "Arquivado"},
        "plan_status_labels": {"planejado": "Planejado", "em_andamento": "Em andamento", "aguardando": "Aguardando", "concluido": "Concluído", "cancelado": "Cancelado"},
    }
    if mode == "alerts":
        status = request.args.get("status", "todos")
        severity = request.args.get("severity", "todas")
        query = request.args.get("q", "").strip()[:100]
        common.update({
            "alerts": list_visible_alerts(role, status, severity, query),
            "filters": {"status": status, "severity": severity, "q": query},
            "alert_status_labels": {"aberto": "Aberto", "em_andamento": "Em andamento", "resolvido": "Resolvido", "arquivado": "Arquivado"},
        })
    else:
        status = request.args.get("status", "todos")
        priority = request.args.get("priority", "todas")
        query = request.args.get("q", "").strip()[:100]
        selected_alert_id = request.args.get("alerta", "").strip()
        try:
            selected_alert_id = int(selected_alert_id) if selected_alert_id else None
        except ValueError:
            selected_alert_id = None
        visible_alerts = list_visible_alerts(role, status="todos", limit=300)
        common.update({
            "plans": list_visible_action_plans(role, status, priority, query),
            "filters": {"status": status, "priority": priority, "q": query},
            "alert_options": visible_alerts,
            "selected_alert_id": selected_alert_id,
        })
    record_event("acesso", "Central de Alertas aberta" if mode == "alerts" else "Plano de Ação aberto", area=role, resource="Central de Alertas" if mode == "alerts" else "Plano de Ação")
    return render_template_string(MANAGEMENT_TEMPLATE, **common)


@app.route("/alertas")
def central_alertas():
    return render_management_page("alerts")


@app.route("/planos-de-acao")
def planos_de_acao():
    return render_management_page("plans")


@app.route("/alertas/criar", methods=["POST"])
def criar_alerta():
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    check_csrf()
    title = request.form.get("title", "").strip()[:140]
    description = request.form.get("description", "").strip()[:3000]
    severity = request.form.get("severity", "media")
    if not title or severity not in ALERT_SEVERITIES:
        abort(400, description="Informe um título e uma prioridade válida para o alerta.")
    visibility = request.form.get("visibility", "ambas") if role == "administrativa" else role
    if visibility not in MANAGEMENT_SCOPES:
        abort(400, description="Visibilidade inválida.")
    sector = request.form.get("sector", "Geral")
    store = request.form.get("store", "Todas")
    if sector not in MANAGEMENT_SECTORS or store not in MANAGEMENT_STORES:
        abort(400, description="Setor ou loja inválidos.")
    dashboard_slug = validate_dashboard_scope(request.form.get("dashboard_slug", ""), role)
    if visibility in {"gerencia", "ambas"} and dashboard_slug and dashboard_slug not in GERENCIA_SLUGS:
        abort(400, description="Um alerta compartilhado com a Gerência só pode apontar para dashboards disponíveis nessa área.")
    if visibility == "compras" and dashboard_slug and dashboard_slug not in COMPRAS_SLUGS:
        abort(400, description="Um alerta da Área de Compra só pode apontar para Controle de Estoque ou Gestão de Trocas.")
    due_date = parse_optional_date(request.form.get("due_date", ""))
    requires_action = request.form.get("requires_action") == "1"
    with database_connection() as connection:
        row = connection.execute(
            """INSERT INTO portal_alerts
               (title, description, severity, status, visibility, store, sector, dashboard_slug, due_date, requires_action, created_by_role, updated_by_role)
               VALUES (%s,%s,%s,'aberto',%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (title, description, severity, visibility, store, sector, dashboard_slug, due_date, requires_action, role, role),
        ).fetchone()
    record_event("alerta", f"Alerta criado: {title}", area=role, resource="Central de Alertas")
    flash("Alerta registrado com sucesso.")
    target = "planos_de_acao" if requires_action else "central_alertas"
    return redirect(url_for(target, alerta=row["id"] if requires_action else None))


@app.route("/alertas/<int:alert_id>/reconhecer", methods=["POST"])
def reconhecer_alerta(alert_id: int):
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    check_csrf()
    scopes = management_visible_scopes(role)
    with database_connection() as connection:
        alert = connection.execute("SELECT id, visibility, title FROM portal_alerts WHERE id=%s", (alert_id,)).fetchone()
        if not alert:
            abort(404)
        if not is_scope_visible(role, alert["visibility"]):
            abort(403)
        connection.execute(
            """INSERT INTO portal_alert_acknowledgements(alert_id, role, acknowledged_at)
               VALUES (%s,%s,NOW()) ON CONFLICT(alert_id, role) DO UPDATE SET acknowledged_at=NOW()""",
            (alert_id, role),
        )
    record_event("alerta", f"Alerta reconhecido: {alert['title']}", area=role, resource="Central de Alertas")
    flash("Alerta marcado como ciente nesta área.")
    return redirect(url_for("central_alertas"))


@app.route("/alertas/<int:alert_id>/status", methods=["POST"])
def atualizar_status_alerta(alert_id: int):
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    check_csrf()
    status = request.form.get("status", "")
    allowed = ALERT_STATUSES if role == "administrativa" else ALERT_STATUSES - {"arquivado"}
    if status not in allowed:
        abort(400, description="Status de alerta inválido.")
    scopes = management_visible_scopes(role)
    placeholders = ",".join(["%s"] * len(scopes))
    with database_connection() as connection:
        row = connection.execute(
            f"""UPDATE portal_alerts SET status=%s, updated_by_role=%s, updated_at=NOW(),
                   resolved_at=CASE WHEN %s='resolvido' THEN NOW() ELSE NULL END
                WHERE id=%s AND visibility IN ({placeholders}) RETURNING title""",
            [status, role, status, alert_id, *scopes],
        ).fetchone()
    if not row:
        abort(404)
    record_event("alerta", f"Status do alerta atualizado: {row['title']} → {status}", area=role, resource="Central de Alertas")
    flash("Status do alerta atualizado.")
    return redirect(url_for("central_alertas"))


@app.route("/alertas/<int:alert_id>/excluir", methods=["POST"])
def excluir_alerta(alert_id: int):
    if current_role() != "administrativa":
        if current_role() is None:
            return redirect(url_for("portal"))
        abort(403)
    check_csrf()
    with database_connection() as connection:
        row = connection.execute("DELETE FROM portal_alerts WHERE id=%s RETURNING title", (alert_id,)).fetchone()
    if not row:
        abort(404)
    record_event("alerta", f"Alerta excluído: {row['title']}", area="administrativa", resource="Central de Alertas")
    flash("Alerta excluído.")
    return redirect(url_for("central_alertas"))


@app.route("/planos-de-acao/criar", methods=["POST"])
def criar_plano_acao():
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    check_csrf()
    title = request.form.get("title", "").strip()[:140]
    action = request.form.get("action", "").strip()[:3000]
    problem = request.form.get("problem", "").strip()[:3000]
    owner = request.form.get("owner", "").strip()[:120]
    priority = request.form.get("priority", "media")
    if not title or not action or priority not in PLAN_PRIORITIES:
        abort(400, description="Informe o título, a ação e uma prioridade válida.")
    visibility = request.form.get("visibility", "ambas") if role == "administrativa" else role
    if visibility not in MANAGEMENT_SCOPES:
        abort(400, description="Visibilidade inválida.")
    sector = request.form.get("sector", "Geral")
    store = request.form.get("store", "Todas")
    if sector not in MANAGEMENT_SECTORS or store not in MANAGEMENT_STORES:
        abort(400, description="Setor ou loja inválidos.")
    due_date = parse_optional_date(request.form.get("due_date", ""))
    dashboard_slug = validate_dashboard_scope(request.form.get("dashboard_slug", ""), role)
    if visibility in {"gerencia", "ambas"} and dashboard_slug and dashboard_slug not in GERENCIA_SLUGS:
        abort(400, description="Um plano compartilhado com a Gerência só pode apontar para dashboards disponíveis nessa área.")
    if visibility == "compras" and dashboard_slug and dashboard_slug not in COMPRAS_SLUGS:
        abort(400, description="Um plano da Área de Compra só pode apontar para Controle de Estoque ou Gestão de Trocas.")
    related_raw = request.form.get("related_alert_id", "").strip()
    related_alert_id = None
    if related_raw:
        try:
            related_alert_id = int(related_raw)
        except ValueError:
            abort(400, description="Alerta relacionado inválido.")
        with database_connection() as connection:
            alert = connection.execute("SELECT id, visibility FROM portal_alerts WHERE id=%s", (related_alert_id,)).fetchone()
        if not alert or not is_scope_visible(role, alert["visibility"]):
            abort(403, description="Você não pode vincular um alerta que não está disponível na sua área.")
        if visibility in {"gerencia", "ambas"} and alert["visibility"] not in {"gerencia", "ambas"}:
            abort(400, description="Um plano compartilhado com a Gerência não pode ser vinculado a um alerta de outra área.")
        if visibility == "compras" and alert["visibility"] != "compras":
            abort(400, description="Um plano da Área de Compra só pode ser vinculado a alertas da própria Área de Compra.")
    with database_connection() as connection:
        row = connection.execute(
            """INSERT INTO portal_action_plans
               (title, problem, action, owner, due_date, priority, status, visibility, store, sector, dashboard_slug, related_alert_id, created_by_role, updated_by_role)
               VALUES (%s,%s,%s,%s,%s,%s,'planejado',%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (title, problem, action, owner, due_date, priority, visibility, store, sector, dashboard_slug, related_alert_id, role, role),
        ).fetchone()
    record_event("plano_acao", f"Plano de ação criado: {title}", area=role, resource="Plano de Ação")
    flash("Plano de ação cadastrado com sucesso.")
    return redirect(url_for("planos_de_acao"))


@app.route("/planos-de-acao/<int:plan_id>/atualizar", methods=["POST"])
def atualizar_plano_acao(plan_id: int):
    role = management_access_role()
    if role is None:
        return redirect(url_for("portal"))
    check_csrf()
    status = request.form.get("status", "")
    if status not in PLAN_STATUSES:
        abort(400, description="Status do plano inválido.")
    owner = request.form.get("owner", "").strip()[:120]
    due_date = parse_optional_date(request.form.get("due_date", ""))
    completion_notes = request.form.get("completion_notes", "").strip()[:1200]
    scopes = management_visible_scopes(role)
    placeholders = ",".join(["%s"] * len(scopes))
    with database_connection() as connection:
        row = connection.execute(
            f"""UPDATE portal_action_plans SET status=%s, owner=%s, due_date=%s,
                   completion_notes=%s, updated_by_role=%s, updated_at=NOW(),
                   completed_at=CASE WHEN %s='concluido' THEN NOW() ELSE NULL END
                WHERE id=%s AND visibility IN ({placeholders}) RETURNING title""",
            [status, owner, due_date, completion_notes, role, status, plan_id, *scopes],
        ).fetchone()
    if not row:
        abort(404)
    record_event("plano_acao", f"Plano atualizado: {row['title']} → {status}", area=role, resource="Plano de Ação")
    flash("Plano de ação atualizado.")
    return redirect(url_for("planos_de_acao"))


@app.route("/planos-de-acao/<int:plan_id>/excluir", methods=["POST"])
def excluir_plano_acao(plan_id: int):
    if current_role() != "administrativa":
        if current_role() is None:
            return redirect(url_for("portal"))
        abort(403)
    check_csrf()
    with database_connection() as connection:
        row = connection.execute("DELETE FROM portal_action_plans WHERE id=%s RETURNING title", (plan_id,)).fetchone()
    if not row:
        abort(404)
    record_event("plano_acao", f"Plano de ação excluído: {row['title']}", area="administrativa", resource="Plano de Ação")
    flash("Plano de ação excluído.")
    return redirect(url_for("planos_de_acao"))

# === FIM DA CENTRAL DE ALERTAS E DO PLANO DE AÇÃO ===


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
    if role == "compras" and slug not in COMPRAS_SLUGS:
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
    elif slug == "controle-de-embalagens":
        allowed_targets = {
            'overviewTrend',
            'productQty',
            'productCost',
            'productWeekly',
            'sacolasAverage',
        }
    elif slug == "dias-estoque-setores":
        allowed_targets = {
            'dias-flv-comparativo',
            'dias-padaria-comparativo',
            'dias-acougue-comparativo',
        }
    elif slug == "custos-internos":
        allowed_targets = {
            'grafico-loja1-1',
            'grafico-loja1-2',
            'grafico-loja1-3',
            'grafico-loja1-4',
            'grafico-loja1-5',
            'grafico-loja1-6',
            'grafico-loja1-7',
            'grafico-loja1-8',
            'grafico-loja1-9',
            'grafico-loja1-10',
            'grafico-loja1-11',
            'grafico-loja2-1',
            'grafico-loja2-2',
            'grafico-loja2-3',
            'grafico-loja2-4',
            'grafico-loja2-5',
            'grafico-loja2-6',
            'grafico-loja2-7',
            'grafico-loja2-8',
            'grafico-loja2-9',
            'grafico-loja2-10',
            'grafico-loja2-11',
            'grafico-loja3-1',
            'grafico-loja3-2',
            'grafico-loja3-3',
            'grafico-loja3-4',
            'grafico-loja3-5',
            'grafico-loja3-6',
            'grafico-loja3-7',
            'grafico-loja3-8',
            'grafico-loja3-9',
            'grafico-loja3-10',
            'grafico-loja3-11',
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
    if slug not in {'controle-de-estoque', 'entrada-de-trocas', 'gestao-de-troca', 'restaurante', *RENTABILIDADE_SLUGS, 'controle-de-embalagens', 'dias-estoque-setores', 'custos-internos'} and "graph1" not in targets:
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



@app.route("/api/intelligence/ingest", methods=["POST"])
def api_intelligence_ingest():
    """Recebe alertas da Inteligência de Gestão usando token de serviço."""
    def api_error(message: str, status: int):
        return jsonify({"ok": False, "error": message}), status

    if not INTELLIGENCE_API_TOKEN:
        return api_error("Integração da Inteligência não configurada no servidor.", 503)

    authorization = request.headers.get("Authorization", "")
    scheme, separator, supplied_token = authorization.partition(" ")
    if (
        scheme.lower() != "bearer"
        or not separator
        or not supplied_token.strip()
        or not hmac.compare_digest(supplied_token.strip(), INTELLIGENCE_API_TOKEN)
    ):
        response, status = api_error("Token de integração inválido ou ausente.", 401)
        response.headers["WWW-Authenticate"] = "Bearer"
        return response, status

    if request.content_length is not None and request.content_length > 1_000_000:
        return api_error("Solicitação excede o tamanho permitido.", 413)
    if not request.is_json:
        return api_error("Envie o conteúdo no formato application/json.", 415)

    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return api_error("Corpo JSON inválido.", 400)

    run_id = str(payload.get("run_id") or "").strip()
    agent_version = str(payload.get("agent_version") or "").strip()[:40]
    metrics_checked = payload.get("metrics_checked")
    alerts = payload.get("alerts")
    dry_run = payload.get("dry_run", False)

    if not run_id or len(run_id) > 100:
        return api_error("run_id ausente ou inválido.", 400)
    if isinstance(metrics_checked, bool) or not isinstance(metrics_checked, int) or metrics_checked < 0:
        return api_error("metrics_checked deve ser um inteiro não negativo.", 400)
    if not isinstance(alerts, list) or len(alerts) > 300:
        return api_error("alerts deve ser uma lista com até 300 registros.", 400)
    if not isinstance(dry_run, bool):
        return api_error("dry_run deve ser true ou false.", 400)

    prepared = []
    seen_keys = set()
    for index, item in enumerate(alerts):
        if not isinstance(item, dict):
            return api_error(f"Alerta na posição {index} não é um objeto válido.", 400)

        source_key = str(item.get("source_key") or "").strip()
        title = str(item.get("title") or "").strip()
        description = str(item.get("description") or "").strip()
        suggested_action = str(item.get("suggested_action") or "").strip()
        severity = str(item.get("severity") or "").strip()
        visibility = str(item.get("visibility") or "").strip()
        store = str(item.get("store") or "").strip()
        sector = str(item.get("sector") or "").strip()
        dashboard_slug = str(item.get("dashboard_slug") or "").strip() or None
        metric_code = str(item.get("metric_code") or "").strip()
        reference_period = str(item.get("reference_period") or "").strip()

        if not source_key.startswith("inteligencia:") or len(source_key) > 250:
            return api_error(f"source_key inválida no alerta {index}.", 400)
        if source_key in seen_keys:
            return api_error(f"source_key duplicada no lote: {source_key}.", 400)
        seen_keys.add(source_key)
        if not title or len(title) > 140:
            return api_error(f"Título ausente ou acima de 140 caracteres no alerta {index}.", 400)
        if severity not in ALERT_SEVERITIES:
            return api_error(f"Prioridade inválida no alerta {index}.", 400)
        if visibility not in MANAGEMENT_SCOPES:
            return api_error(f"Visibilidade inválida no alerta {index}.", 400)
        if store not in MANAGEMENT_STORES:
            return api_error(f"Loja inválida no alerta {index}: {store}.", 400)
        if sector not in MANAGEMENT_SECTORS:
            return api_error(f"Setor inválido no alerta {index}: {sector}.", 400)
        if not metric_code or len(metric_code) > 100:
            return api_error(f"metric_code ausente ou inválido no alerta {index}.", 400)
        if dashboard_slug:
            if dashboard_slug not in DASHBOARDS:
                return api_error(f"Dashboard inexistente no alerta {index}: {dashboard_slug}.", 400)
            if visibility in {"gerencia", "ambas"} and dashboard_slug not in GERENCIA_SLUGS:
                return api_error(
                    f"Dashboard {dashboard_slug} não está disponível para a visibilidade {visibility}.", 400
                )
            if visibility == "compras" and dashboard_slug not in COMPRAS_SLUGS:
                return api_error(
                    f"Dashboard {dashboard_slug} não está disponível para a Área de Compra.", 400
                )

        def optional_number(value, field_name):
            if value is None or value == "":
                return None
            if isinstance(value, bool):
                raise ValueError(field_name)
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise ValueError(field_name)
            if not math.isfinite(number):
                raise ValueError(field_name)
            return number

        try:
            observed_value = optional_number(item.get("observed_value"), "observed_value")
            threshold_value = optional_number(item.get("threshold_value"), "threshold_value")
        except ValueError as exc:
            return api_error(f"Valor numérico inválido no alerta {index}: {exc}.", 400)

        # A Central de Alertas utiliza description como texto principal.
        # Incluímos nela a ação e os metadados do indicador sem alterar o template.
        description_parts = []
        if description:
            description_parts.append(description)
        if suggested_action:
            description_parts.append("Ação sugerida: " + suggested_action)
        description_parts.append("Indicador: " + metric_code)
        if observed_value is not None:
            description_parts.append("Valor observado: " + format(observed_value, ".6g"))
        if threshold_value is not None:
            description_parts.append("Limite: " + format(threshold_value, ".6g"))
        if reference_period:
            description_parts.append("Período de referência: " + reference_period[:120])
        full_description = "\n\n".join(description_parts)[:3000]

        prepared.append({
            "source_key": source_key,
            "title": title,
            "description": full_description,
            "severity": severity,
            "visibility": visibility,
            "store": store,
            "sector": sector,
            "dashboard_slug": dashboard_slug,
        })

    # dry_run verifica também a conectividade com o PostgreSQL, mas não grava.
    created = 0
    updated = 0
    try:
        with database_connection() as connection:
            connection.execute("SELECT 1").fetchone()
            if not dry_run:
                for item in prepared:
                    row = connection.execute(
                        """INSERT INTO portal_alerts
                           (source_key, title, description, severity, status, visibility,
                            store, sector, dashboard_slug, due_date, requires_action,
                            created_by_role, updated_by_role)
                           VALUES (%s, %s, %s, %s, 'aberto', %s, %s, %s, %s,
                                   NULL, FALSE, 'inteligencia_gestao', 'inteligencia_gestao')
                           ON CONFLICT (source_key) WHERE source_key IS NOT NULL
                           DO UPDATE SET
                               title = EXCLUDED.title,
                               description = EXCLUDED.description,
                               severity = EXCLUDED.severity,
                               visibility = EXCLUDED.visibility,
                               store = EXCLUDED.store,
                               sector = EXCLUDED.sector,
                               dashboard_slug = EXCLUDED.dashboard_slug,
                               updated_by_role = 'inteligencia_gestao',
                               updated_at = NOW()
                           RETURNING id, (xmax = 0) AS inserted""",
                        (
                            item["source_key"], item["title"], item["description"],
                            item["severity"], item["visibility"], item["store"],
                            item["sector"], item["dashboard_slug"],
                        ),
                    ).fetchone()
                    if row and row["inserted"]:
                        created += 1
                    else:
                        updated += 1
    except Exception:
        app.logger.exception("Falha ao receber lote da Inteligência de Gestão; run_id=%s", run_id)
        return api_error("Falha ao registrar os alertas. Nenhuma alteração do lote foi confirmada.", 500)

    return jsonify({
        "ok": True,
        "run_id": run_id,
        "agent_version": agent_version,
        "metrics_checked": metrics_checked,
        "received": len(prepared),
        "created": created,
        "updated": updated,
        "dry_run": dry_run,
    }), 200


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
