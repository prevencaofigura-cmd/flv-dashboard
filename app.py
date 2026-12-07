from __future__ import annotations

import hmac
import json
import os
import secrets
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template_string,
    request,
    send_from_directory,
    session,
    url_for,
)

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BASE_DIR / "dashboard"
PORTAL_FILE = "Portal Supermercado Figura.html"
UPDATE_MANIFEST_FILE = DASHBOARD_DIR / "dashboard_updates.json"

# Senhas e chave de sessão são configuradas nas Environment Variables do Render.
# Não coloque senhas diretamente neste arquivo nem no repositório Git.
SECRET_KEY = os.environ.get("SECRET_KEY", "").strip()
GERENCIA_PASSWORD = os.environ.get("GERENCIA_PASSWORD", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

missing_env = [
    name
    for name, value in (
        ("SECRET_KEY", SECRET_KEY),
        ("GERENCIA_PASSWORD", GERENCIA_PASSWORD),
        ("ADMIN_PASSWORD", ADMIN_PASSWORD),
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
}

GERENCIA_SLUGS = {
    slug
    for slug, item in DASHBOARDS.items()
    if item["category"] in {"FLV", "Açougue", "Padaria", "Frente de Caixa"}
}
ADMIN_SLUGS = set(DASHBOARDS)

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
*{box-sizing:border-box}body{margin:0;min-height:100vh;color:var(--text);background:radial-gradient(ellipse at 12% 0%,rgba(48,111,150,.22),transparent 36%),var(--bg);font-family:Inter,Segoe UI,Arial,sans-serif}.shell{width:min(1180px,calc(100% - 36px));margin:auto;padding:30px 0 48px}.top{display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}.brand{font-size:12px;font-weight:800;letter-spacing:.13em;color:var(--accent)}.muted{color:var(--muted)}h1{font-size:clamp(26px,4vw,38px);margin:10px 0}.sub{color:var(--muted);line-height:1.6}.actions{display:flex;gap:10px;align-items:center}.link,.logout{border:1px solid var(--line);border-radius:10px;padding:10px 13px;color:#d5e4f2;background:#101d30;text-decoration:none;font-size:12px}.logout{cursor:pointer}.toolbar{display:flex;justify-content:space-between;gap:14px;align-items:center;flex-wrap:wrap;margin:28px 0 14px}.search{width:min(330px,100%);padding:12px 14px;border:1px solid var(--line);border-radius:10px;background:#0d1a2b;color:var(--text)}.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}.filter{border:1px solid var(--line);border-radius:99px;padding:8px 12px;color:#c0d0df;background:#0d1a2b;cursor:pointer;font-size:12px}.filter.active{background:var(--accent);border-color:var(--accent);color:#06151b}.grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.card{min-height:176px;display:flex;flex-direction:column;text-decoration:none;color:var(--text);padding:18px;border:1px solid var(--line);border-radius:17px;background:linear-gradient(145deg,#122238,#0c192a)}.card:hover{border-color:#43d3c288;transform:translateY(-2px)}.head{display:flex;justify-content:space-between;align-items:center}.icon{font-size:22px}.tag{font-size:10px;color:#91dbd1;background:#43d3c21a;padding:6px 9px;border-radius:99px}.card h2{font-size:16px;margin:18px 0 7px}.card p{font-size:12px;color:var(--muted);line-height:1.5;margin:0}.updated{display:flex;align-items:center;gap:6px;margin-top:12px;color:#91a9bf;font-size:11px;line-height:1.4}.updated .clock{font-size:12px}.open{margin-top:auto;padding-top:15px;color:#a6e8de;font-size:12px;font-weight:700}.empty{display:none;color:var(--muted);padding:24px;text-align:center}.foot{margin-top:28px;color:#71869d;font-size:11px}@media(max-width:850px){.grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:560px){.grid{grid-template-columns:1fr}.shell{width:calc(100% - 26px)}.actions{width:100%;justify-content:space-between}}
</style></head><body><main class="shell"><header class="top"><div><div class="brand">SUPERMERCADO FIGURA • CENTRAL DE INDICADORES</div><h1>{{ area_title }}</h1><div class="sub">{{ area_description }}</div></div><div class="actions"><a class="link" href="/">Portal inicial</a><form method="post" action="/logout"><input type="hidden" name="csrf_token" value="{{ csrf_token }}"><button class="logout" type="submit">Sair</button></form></div></header>
<div class="toolbar"><strong>{{ dashboards|length }} dashboards disponíveis</strong><input id="search" class="search" type="search" placeholder="Buscar por painel ou setor" aria-label="Buscar dashboards"></div>
<div class="filters"><button class="filter active" data-filter="Todos">Todos</button>{% for category in categories %}<button class="filter" data-filter="{{ category }}">{{ category }}</button>{% endfor %}</div>
<section id="grid" class="grid">{% for item in dashboards %}<a class="card" href="/dashboards/{{ item.slug }}" data-category="{{ item.category }}" data-title="{{ item.title }} {{ item.category }}"><div class="head"><span class="icon">{{ item.icon }}</span><span class="tag">{{ item.category }}</span></div><h2>{{ item.title }}</h2><p>{{ item.description }}</p><div class="updated"><span class="clock">◷</span><span>Última atualização: {{ item.last_updated }}</span></div><div class="open">Abrir dashboard →</div></a>{% endfor %}</section><div id="empty" class="empty">Nenhum dashboard corresponde à busca.</div><footer class="foot">Supermercado Figura • Área de acesso restrito</footer></main>
<script>
const cards=[...document.querySelectorAll('.card')],buttons=[...document.querySelectorAll('.filter')],search=document.getElementById('search'),empty=document.getElementById('empty');let active='Todos';function filterCards(){const term=search.value.trim().toLocaleLowerCase('pt-BR');let count=0;cards.forEach(card=>{const ok=(active==='Todos'||card.dataset.category===active)&&card.dataset.title.toLocaleLowerCase('pt-BR').includes(term);card.style.display=ok?'flex':'none';if(ok)count++;});empty.style.display=count?'none':'block';}buttons.forEach(button=>button.addEventListener('click',()=>{active=button.dataset.filter;buttons.forEach(item=>item.classList.toggle('active',item===button));filterCards();}));search.addEventListener('input',filterCards);
</script></body></html>"""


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
    supplied = request.form.get("csrf_token", "")
    if not expected or not supplied or not hmac.compare_digest(expected, supplied):
        abort(400, description="Solicitação inválida. Atualize a página e tente novamente.")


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
        description = "Acesso aos indicadores de FLV, Açougue, Padaria e Frente de Caixa das três lojas."
    else:
        slugs = ADMIN_SLUGS
        title = "ÁREA ADMINISTRATIVA"
        description = "Acesso a todos os dashboards publicados do Supermercado Figura."

    updates = load_dashboard_updates()
    items = []
    for slug, data in DASHBOARDS.items():
        if slug in slugs:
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
        csrf_token=csrf_value(),
    )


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
    return send_from_directory(DASHBOARD_DIR, PORTAL_FILE)


@app.route("/login/<area>", methods=["GET", "POST"])
def login(area: str):
    if area not in {"gerencia", "administrativa"}:
        abort(404)

    if current_role() == area and request.method == "GET":
        return redirect(url_for("area", area=area))

    title = "ÁREA GERÊNCIA" if area == "gerencia" else "ÁREA ADMINISTRATIVA"
    description = (
        "Acesse os gráficos de FLV, Açougue, Padaria e Frente de Caixa das três lojas."
        if area == "gerencia"
        else "Acesse todos os gráficos publicados no portal do Supermercado Figura."
    )

    if request.method == "POST":
        check_csrf()
        key = (request.remote_addr or "desconhecido", area)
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
    return render_area(role)


@app.route("/dashboards/<slug>")
def abrir_dashboard(slug: str):
    denial = require_dashboard_access(slug)
    if denial is not None:
        return denial
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS[slug]["file"])


@app.route("/logout", methods=["POST"])
def logout():
    check_csrf()
    session.clear()
    return redirect(url_for("portal"))


# Rotas antigas preservadas, mas agora também exigem login válido.
@app.route("/loja1")
def loja1():
    denial = require_dashboard_access("flv-loja-1")
    if denial is not None:
        return denial
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-1"]["file"])


@app.route("/loja2")
def loja2():
    denial = require_dashboard_access("flv-loja-2")
    if denial is not None:
        return denial
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-2"]["file"])


@app.route("/loja3")
def loja3():
    denial = require_dashboard_access("flv-loja-3")
    if denial is not None:
        return denial
    return send_from_directory(DASHBOARD_DIR, DASHBOARDS["flv-loja-3"]["file"])


@app.route("/health")
def health():
    return {"status": "ok"}, 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
