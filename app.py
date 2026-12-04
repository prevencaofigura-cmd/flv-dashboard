from flask import Flask, abort, send_from_directory
from pathlib import Path
import os

app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_DIR = BASE_DIR / "dashboard"
PORTAL_FILE = "Portal Supermercado Figura.html"

# Os nomes abaixo precisam corresponder exatamente aos arquivos existentes
# dentro da pasta dashboard do repositório.
DASHBOARDS = {
    "flv-loja-1": "FLV Loja 1.html",
    "flv-loja-2": "FLV Loja 2.html",
    "flv-loja-3": "FLV Loja 3.html",
    "acougue-loja-1": "Açougue Loja 1.html",
    "acougue-loja-2": "Açougue Loja 2.html",
    "acougue-loja-3": "Açougue Loja 3.html",
    "padaria-loja-1": "Padaria Loja 1.html",
    "padaria-loja-2": "Padaria Loja 2.html",
    "padaria-loja-3": "Padaria Loja 3.html",
    "controle-frente-caixa": "Controle de Frente de Caixa.html",
    "gestao-de-troca": "Gestão de Troca.html",
    "restaurante": "Restaurante.html",
}


@app.route("/")
def portal():
    """Página inicial com acesso a todos os painéis."""
    return send_from_directory(DASHBOARD_DIR, PORTAL_FILE)


@app.route("/dashboards/<slug>")
def abrir_dashboard(slug):
    """Abre somente dashboards previamente autorizados no dicionário."""
    arquivo = DASHBOARDS.get(slug)
    if arquivo is None:
        abort(404)
    return send_from_directory(DASHBOARD_DIR, arquivo)


# Rotas antigas mantidas para que links já compartilhados continuem funcionando.
@app.route("/loja1")
def loja1():
    return send_from_directory(DASHBOARD_DIR, "FLV Loja 1.html")


@app.route("/loja2")
def loja2():
    return send_from_directory(DASHBOARD_DIR, "FLV Loja 2.html")


@app.route("/loja3")
def loja3():
    return send_from_directory(DASHBOARD_DIR, "FLV Loja 3.html")


@app.route("/health")
def health():
    return {"status": "ok"}, 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
