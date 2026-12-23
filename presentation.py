# -*- coding: utf-8 -*-
"""Catálogo e interface do Modo Apresentação do Portal Supermercado Figura.

Este módulo não modifica os HTMLs originais dos dashboards. Ele lê seus gráficos
Plotly e monta metadados para exibição individual em uma tela de apresentação.
"""
from __future__ import annotations

import html
import json
import re
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


class _Node:
    __slots__ = ("tag", "attrs", "parent", "children", "parts")

    def __init__(self, tag: str, attrs: dict[str, str | None], parent: "_Node | None" = None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_Node] = []
        self.parts: list[str] = []

    def text(self) -> str:
        values = list(self.parts)
        for child in self.children:
            if child.tag not in {"script", "style", "noscript"}:
                values.append(child.text())
        return " ".join(part for part in values if part).strip()

    def descendants(self):
        for child in self.children:
            yield child
            yield from child.descendants()


class _DashboardHTMLParser(HTMLParser):
    VOID_TAGS = {
        "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = _Node(tag.lower(), dict(attrs), self.stack[-1])
        self.stack[-1].children.append(node)
        if tag.lower() not in self.VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in self.VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        if any(node.tag in {"script", "style", "noscript"} for node in self.stack):
            return
        if data.strip():
            self.stack[-1].parts.append(data.strip())


def _classes(node: _Node) -> set[str]:
    return set(str(node.attrs.get("class") or "").split())


def _clean_title(value: Any) -> str:
    text = html.unescape(str(value or ""))
    text = re.sub(r"<[^>]*>", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" \t\r\n•-–—")
    return text[:180]


def _card_for(node: _Node) -> _Node:
    current = node.parent
    fallback = node.parent or node
    while current is not None:
        classes = _classes(current)
        if classes.intersection({"chart-card", "section-card", "grafico", "chart-panel", "chart-container", "panel"}):
            return current
        if current.tag in {"section", "article"}:
            fallback = current
        current = current.parent
    return fallback


def _card_title(card: _Node | None) -> str:
    if card is None:
        return ""
    preferred = {"chart-title", "chart-subtitle", "section-title", "chart-heading", "card-title"}
    local_title = ""
    for node in card.descendants():
        if _classes(node).intersection(preferred):
            local_title = _clean_title(node.text())
            if local_title:
                break
    if not local_title:
        for node in card.descendants():
            if node.tag in {"h2", "h3", "h4", "h5", "h6"}:
                local_title = _clean_title(node.text())
                if local_title:
                    break
    if not local_title:
        return ""

    # Em Controle de Estoque, o título de cada cartão é genérico. Acrescenta
    # loja e seção que estão nos contêineres superiores do próprio gráfico.
    context = []
    current = card.parent
    while current is not None:
        if current.tag == "article":
            for node in current.descendants():
                if node.tag in {"h3", "h4"}:
                    value = _clean_title(node.text())
                    if value and value not in context:
                        context.append(value)
                    break
        elif current.tag == "section":
            for node in current.descendants():
                if node.tag in {"h1", "h2"}:
                    value = _clean_title(node.text())
                    if value and value not in context:
                        context.append(value)
                    break
        current = current.parent
    prefix = " · ".join(reversed(context))
    return f"{prefix} · {local_title}" if prefix else local_title


def _parse_chart_nodes(source: str) -> dict[str, dict[str, str]]:
    """Identifica gráficos estáticos e gráficos dinâmicos declarados pelo dashboard.

    Dashboards com abas/filtros podem criar Plotly.react somente após interação.
    Para esses painéis, a meta sf-presentation-charts declara o ID do gráfico,
    o título da opção e a aba que deve ser ativada antes da captura.
    """
    parser = _DashboardHTMLParser()
    try:
        parser.feed(source)
        parser.close()
    except Exception:
        # O parser é tolerante a pequenos trechos HTML legados incompletos.
        pass

    divs_by_id: dict[str, _Node] = {}
    presentation_specs: list[dict] = []
    for node in parser.root.descendants():
        if node.tag == "meta" and str(node.attrs.get("name") or "").casefold() == "sf-presentation-charts":
            raw = str(node.attrs.get("content") or "").strip()
            if raw:
                try:
                    import json
                    decoded = json.loads(raw)
                    if isinstance(decoded, list):
                        presentation_specs = [item for item in decoded if isinstance(item, dict)]
                except (TypeError, ValueError):
                    presentation_specs = []
        elif node.tag == "div":
            graph_id = str(node.attrs.get("id") or "").strip()
            if graph_id:
                divs_by_id[graph_id] = node

    result: dict[str, dict[str, str]] = {}
    declared_graph_ids: set[str] = set()
    for spec in presentation_specs:
        graph_id = str(spec.get("graph_id") or spec.get("id") or "").strip()
        presentation_id = str(spec.get("id") or graph_id).strip()
        if not graph_id or not presentation_id or graph_id not in divs_by_id:
            continue
        declared_graph_ids.add(graph_id)
        node = divs_by_id[graph_id]
        title = _clean_title(spec.get("title")) or _card_title(_card_for(node))
        result[presentation_id] = {
            "title": title,
            "kind": "presentation_dynamic",
            "graph_id": graph_id,
            "presentation_tab": str(spec.get("tab") or ""),
        }

    for node in parser.root.descendants():
        if node.tag != "div":
            continue
        graph_id = str(node.attrs.get("id") or "").strip()
        if not graph_id or graph_id in declared_graph_ids:
            continue
        classes = _classes(node)
        is_plotly = "plotly-graph-div" in classes
        is_dynamic_plot = graph_id in {"grafico-valores", "grafico-percentual"} or (
            graph_id.startswith("grafico-") and "chart" in classes
        )
        if not is_plotly and not is_dynamic_plot:
            continue
        card = _card_for(node)
        result[graph_id] = {
            "title": _card_title(card),
            "kind": "plotly" if is_plotly else "dynamic",
        }
    return result




_PLOTLY_CALL_RE = re.compile(
    r"Plotly\.newPlot\s*\(\s*(['\"])(.*?)\1\s*,", re.DOTALL
)


def _skip_ws(source: str, position: int) -> int:
    while position < len(source) and source[position].isspace():
        position += 1
    return position


def _extract_plotly_calls(source: str, wanted_ids: set[str]) -> dict[str, tuple[list, dict]]:
    decoder = json.JSONDecoder()
    result: dict[str, tuple[list, dict]] = {}
    for match in _PLOTLY_CALL_RE.finditer(source):
        graph_id = match.group(2)
        if graph_id not in wanted_ids or graph_id in result:
            continue
        position = _skip_ws(source, match.end())
        try:
            data, position = decoder.raw_decode(source, position)
            position = _skip_ws(source, position)
            if position < len(source) and source[position] == ",":
                position += 1
            position = _skip_ws(source, position)
            layout, _ = decoder.raw_decode(source, position)
            if isinstance(data, list) and isinstance(layout, dict):
                result[graph_id] = (data, layout)
        except (json.JSONDecodeError, TypeError, ValueError):
            continue
    return result


def _axis_layout_name(axis_ref: str, axis_type: str) -> str:
    suffix = axis_ref[1:] if axis_ref.startswith(axis_type) else ""
    return f"{axis_type}axis{suffix}"


def _domain_for_axis(layout: dict, axis_ref: str, axis_type: str) -> list[float]:
    axis = layout.get(_axis_layout_name(axis_ref, axis_type), {})
    domain = axis.get("domain") if isinstance(axis, dict) else None
    if isinstance(domain, list) and len(domain) == 2:
        try:
            return [float(domain[0]), float(domain[1])]
        except (TypeError, ValueError):
            pass
    return [0.0, 1.0]


def _axis_label(layout: dict, axis_ref: str, axis_type: str) -> str:
    axis = layout.get(_axis_layout_name(axis_ref, axis_type), {})
    title = axis.get("title", {}) if isinstance(axis, dict) else {}
    if isinstance(title, dict):
        return _clean_title(title.get("text"))
    return _clean_title(title)


def _annotation_title(layout: dict, x_domain: list[float], y_top: float) -> str:
    candidates = []
    for annotation in layout.get("annotations", []) or []:
        if not isinstance(annotation, dict):
            continue
        if annotation.get("xref", "paper") != "paper" or annotation.get("yref", "paper") != "paper":
            continue
        title = _clean_title(annotation.get("text"))
        if not title or len(title) > 150:
            continue
        lowered = title.casefold()
        if any(term in lowered for term in ("legenda das cores", "meta figura", "média abras", "mostra o valor", "mostram a composição")):
            continue
        try:
            y_value = float(annotation.get("y", y_top))
            x_value = float(annotation.get("x", (x_domain[0] + x_domain[1]) / 2))
        except (TypeError, ValueError):
            continue
        if not (x_domain[0] - 0.03 <= x_value <= x_domain[1] + 0.03):
            continue
        distance = abs(y_value - y_top)
        if distance <= 0.08:
            candidates.append((distance, title))
    if not candidates:
        return ""
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def _subplots_for_figure(
    *, slug: str, source_title: str, category: str, graph_id: str,
    card_title: str, data: list, layout: dict,
) -> list[dict]:
    groups: list[dict] = []
    cartesian: dict[tuple[str, str], list[int]] = {}
    domains: dict[tuple[str, tuple[float, float]], list[int]] = {}

    for index, trace in enumerate(data):
        if not isinstance(trace, dict):
            continue
        trace_type = str(trace.get("type") or "scatter")
        if trace_type in {"pie", "table", "treemap", "sunburst", "icicle", "funnelarea"} or isinstance(trace.get("domain"), dict):
            domain = trace.get("domain") or {}
            y_values = domain.get("y", [0.0, 1.0])
            try:
                y_key = (round(float(y_values[0]), 3), round(float(y_values[1]), 3))
            except (TypeError, ValueError, IndexError):
                y_key = (0.0, 1.0)
            domains.setdefault((trace_type, y_key), []).append(index)
        else:
            x_ref = str(trace.get("xaxis") or "x")
            y_ref = str(trace.get("yaxis") or "y")
            cartesian.setdefault((x_ref, y_ref), []).append(index)

    counter = 0
    for (x_ref, y_ref), indexes in cartesian.items():
        counter += 1
        x_domain = _domain_for_axis(layout, x_ref, "x")
        y_domain = _domain_for_axis(layout, y_ref, "y")
        title = _annotation_title(layout, x_domain, y_domain[1])
        if not title:
            axis_label = _axis_label(layout, y_ref, "y") or _axis_label(layout, x_ref, "x")
            if card_title and axis_label and axis_label.casefold() not in card_title.casefold():
                title = f"{card_title} — {axis_label}"
            else:
                title = card_title or axis_label
        if not title:
            title = f"Gráfico {counter}"
        groups.append({
            "id": f"{slug}|{graph_id}|cartesian|{x_ref}|{y_ref}",
            "slug": slug,
            "source_title": source_title,
            "category": category,
            "title": title,
            "graph_id": graph_id,
            "kind": "cartesian",
            "xaxis_ref": x_ref,
            "yaxis_ref": y_ref,
            "trace_indexes": indexes,
            "x_domain": x_domain,
            "y_domain": y_domain,
            "order": counter,
        })

    for (trace_type, y_key), indexes in domains.items():
        counter += 1
        x_domains = []
        for index in indexes:
            domain = data[index].get("domain") or {}
            values = domain.get("x", [0.0, 1.0])
            try:
                x_domains.append([float(values[0]), float(values[1])])
            except (TypeError, ValueError, IndexError):
                pass
        x_domain = [min((item[0] for item in x_domains), default=0.0), max((item[1] for item in x_domains), default=1.0)]
        title = _annotation_title(layout, x_domain, y_key[1]) or card_title
        if not title:
            label = "Tabela" if trace_type == "table" else "Composição"
            title = f"{label} {counter}"
        groups.append({
            "id": f"{slug}|{graph_id}|domain|{trace_type}|{y_key[0]}|{y_key[1]}",
            "slug": slug,
            "source_title": source_title,
            "category": category,
            "title": title,
            "graph_id": graph_id,
            "kind": "domain",
            "domain_type": trace_type,
            "trace_indexes": indexes,
            "x_domain": x_domain,
            "y_domain": list(y_key),
            "order": counter,
        })

    return groups


_CATALOG_CACHE_KEY: tuple | None = None
_CATALOG_CACHE: list[dict] | None = None


def build_presentation_catalog(
    dashboards: dict[str, dict],
    dashboard_dir: Path,
    *,
    excluded_slugs: set[str] | None = None,
) -> list[dict]:
    """Retorna grupos de dashboards com opções para cada gráfico/subgráfico."""
    global _CATALOG_CACHE_KEY, _CATALOG_CACHE
    excluded = excluded_slugs or set()
    key_parts = []
    for slug, item in dashboards.items():
        if slug in excluded:
            continue
        path = Path(dashboard_dir) / item.get("file", "")
        if path.is_file():
            stat = path.stat()
            key_parts.append((slug, str(path), stat.st_mtime_ns, stat.st_size))
    cache_key = tuple(key_parts)
    if _CATALOG_CACHE_KEY == cache_key and _CATALOG_CACHE is not None:
        return _CATALOG_CACHE

    result: list[dict] = []
    for slug, item in dashboards.items():
        if slug in excluded:
            continue
        path = Path(dashboard_dir) / item.get("file", "")
        if not path.is_file():
            continue
        try:
            source = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        graph_nodes = _parse_chart_nodes(source)
        if not graph_nodes:
            continue
        wanted_ids = {
            str(node_info.get("graph_id") or catalog_id)
            for catalog_id, node_info in graph_nodes.items()
            if node_info.get("kind") != "presentation_dynamic"
        }
        calls = _extract_plotly_calls(source, wanted_ids)
        slides: list[dict] = []
        for catalog_id, node_info in graph_nodes.items():
            graph_id = str(node_info.get("graph_id") or catalog_id)
            card_title = node_info.get("title", "")
            if node_info.get("kind") == "presentation_dynamic":
                slides.append({
                    "id": f"{slug}|{catalog_id}|dynamic",
                    "slug": slug,
                    "source_title": item.get("title", slug),
                    "category": item.get("category", "Outros"),
                    "title": card_title or item.get("title", "Gráfico"),
                    "graph_id": graph_id,
                    "kind": "dynamic",
                    "trace_indexes": [],
                    "presentation_tab": node_info.get("presentation_tab") or "",
                    "order": len(slides) + 1,
                })
                continue
            figure = calls.get(graph_id)
            if figure:
                data, layout = figure
                subplots = _subplots_for_figure(
                    slug=slug,
                    source_title=item.get("title", slug),
                    category=item.get("category", "Outros"),
                    graph_id=graph_id,
                    card_title=card_title,
                    data=data,
                    layout=layout,
                )
                if subplots:
                    slides.extend(subplots)
                else:
                    slides.append({
                        "id": f"{slug}|{graph_id}|empty",
                        "slug": slug,
                        "source_title": item.get("title", slug),
                        "category": item.get("category", "Outros"),
                        "title": card_title or item.get("title", "Gráfico"),
                        "graph_id": graph_id,
                        "kind": "empty",
                        "trace_indexes": [],
                        "order": 1,
                    })
            else:
                slides.append({
                    "id": f"{slug}|{graph_id}|dynamic",
                    "slug": slug,
                    "source_title": item.get("title", slug),
                    "category": item.get("category", "Outros"),
                    "title": card_title or item.get("title", "Gráfico"),
                    "graph_id": graph_id,
                    "kind": "dynamic",
                    "trace_indexes": [],
                    "order": 1,
                })

        if slides:
            result.append({
                "slug": slug,
                "title": item.get("title", slug),
                "category": item.get("category", "Outros"),
                "icon": item.get("icon", "📊"),
                "slides": slides,
                "count": len(slides),
            })

    _CATALOG_CACHE_KEY = cache_key
    _CATALOG_CACHE = result
    return result


PRESENTATION_TEMPLATE = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Modo Apresentação — Supermercado Figura</title>
<style>
:root{color-scheme:dark;--bg:#07111f;--panel:#101d30;--panel2:#0d1a2b;--line:rgba(180,205,230,.15);--text:#edf4fb;--muted:#9aadc2;--accent:#43d3c2;--cyan:#22d3ee}
*{box-sizing:border-box}body{margin:0;min-height:100vh;background:radial-gradient(ellipse at 9% 0%,rgba(48,111,150,.2),transparent 34%),var(--bg);color:var(--text);font-family:Inter,Segoe UI,Arial,sans-serif}
button,input,select{font:inherit}.shell{width:min(1500px,calc(100% - 34px));margin:auto;padding:24px 0 48px}.top{display:flex;justify-content:space-between;gap:18px;align-items:center;flex-wrap:wrap}.brand{font-size:11px;font-weight:800;letter-spacing:.15em;color:var(--accent)}h1{font-size:clamp(27px,4vw,38px);margin:8px 0}.sub{max-width:820px;color:var(--muted);font-size:13px;line-height:1.55}.top-actions{display:flex;gap:9px;align-items:center}.btn,.link{border:1px solid var(--line);border-radius:10px;padding:10px 14px;background:#122238;color:#e8f2fb;text-decoration:none;font-size:12px;font-weight:700;cursor:pointer}.btn.primary{background:var(--accent);border-color:var(--accent);color:#06151b}.btn:disabled{opacity:.45;cursor:not-allowed}.btn.danger{border-color:#9b464655;color:#ffc4c4;background:#401d2633}.panel{margin-top:21px;border:1px solid var(--line);border-radius:18px;background:linear-gradient(145deg,#101f33,#0b1728);padding:18px}.panel-title{display:flex;justify-content:space-between;gap:12px;align-items:center;flex-wrap:wrap;margin-bottom:13px}.panel-title h2{font-size:15px;margin:0}.hint{font-size:11px;color:var(--muted)}.toolbar{display:flex;gap:9px;align-items:center;flex-wrap:wrap}.search{min-width:min(360px,100%);flex:1;padding:11px 13px;border:1px solid #2b4058;border-radius:10px;background:#081626;color:var(--text);outline:none}.search:focus{border-color:var(--accent)}.groups{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;margin-top:14px}.group{border:1px solid var(--line);border-radius:13px;background:#0b192a;overflow:hidden}.group summary{display:flex;align-items:center;gap:10px;list-style:none;padding:13px;cursor:pointer}.group summary::-webkit-details-marker{display:none}.group summary:after{content:'⌄';margin-left:auto;color:var(--muted)}.group[open] summary:after{content:'⌃'}.group-check{accent-color:var(--accent);width:16px;height:16px}.group-name{font-size:12px;font-weight:800}.group-meta{font-size:10px;color:var(--muted);margin-left:auto;margin-right:10px}.options{padding:0 12px 12px;display:grid;gap:6px}.option{display:flex;gap:9px;align-items:flex-start;border-radius:8px;padding:8px 9px;background:#122238;color:#d9e6f2;font-size:11px;line-height:1.4;cursor:pointer}.option:hover{background:#18314b}.option input{margin:1px 0 0;accent-color:var(--accent);flex:0 0 auto}.option small{display:block;color:#90a6bc;font-size:10px;margin-top:2px}.configuration{display:grid;grid-template-columns:1fr 1fr 1fr;gap:11px}.control-box{border:1px solid var(--line);border-radius:11px;padding:11px;background:#0c1a2c}.control-box label{display:block;font-size:10px;color:var(--muted);margin-bottom:7px;text-transform:uppercase;letter-spacing:.06em;font-weight:800}.control-box select,.control-box input{width:100%;padding:10px;border:1px solid #2b4058;border-radius:8px;background:#071525;color:var(--text)}.modes{display:flex;gap:8px}.mode{flex:1;display:flex;align-items:center;gap:7px;padding:10px;border:1px solid #2b4058;border-radius:8px;background:#071525;font-size:11px;cursor:pointer}.mode input{width:auto;accent-color:var(--accent)}.selection{margin-top:15px;border-top:1px solid var(--line);padding-top:13px}.selection-head{display:flex;justify-content:space-between;gap:10px;align-items:center;margin-bottom:9px}.selection-head strong{font-size:12px}.selected-list{display:grid;gap:6px}.selected-row{display:flex;gap:8px;align-items:center;padding:8px 10px;border:1px solid var(--line);border-radius:9px;background:#0a1727}.selected-row .number{color:var(--accent);font-size:11px;font-weight:800;width:24px}.selected-row .name{font-size:11px;flex:1;min-width:0}.selected-row .name small{display:block;color:var(--muted);font-size:10px;margin-top:2px}.mini{border:1px solid var(--line);border-radius:7px;background:#122238;color:#d8e6f2;padding:5px 8px;font-size:10px;cursor:pointer}.empty-selection{color:var(--muted);font-size:11px;padding:11px;border:1px dashed var(--line);border-radius:9px}.save-row{display:flex;gap:9px;flex-wrap:wrap;margin-top:14px}.save-row input{flex:1;min-width:200px;padding:10px 12px;border:1px solid #2b4058;border-radius:9px;background:#071525;color:var(--text)}.saved-list{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:11px}.saved-item{display:flex;gap:6px;align-items:center;padding:6px 8px;border:1px solid var(--line);border-radius:9px;background:#0b192a;font-size:10px}.saved-item button{border:0;background:none;color:#cbd9e7;cursor:pointer}.foot{margin-top:20px;color:#7288a0;font-size:10px;line-height:1.6}
.stage{display:none;position:fixed;inset:0;z-index:10000;background:#050816}.stage.active{display:flex;flex-direction:column}.stage-top{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:11px 16px;background:linear-gradient(90deg,#0c192a,#101f33);border-bottom:1px solid #253b53;min-height:68px}.stage-brand{font-size:10px;font-weight:800;letter-spacing:.14em;color:var(--accent)}.stage-title{font-size:clamp(15px,2vw,24px);font-weight:800;margin-top:4px}.stage-source{font-size:10px;color:#91a7bd;margin-top:3px}.stage-actions{display:flex;gap:7px;align-items:center;flex-wrap:wrap}.stage-actions button{border:1px solid #34506c;border-radius:8px;background:#142940;color:#e4eff8;padding:9px 11px;font-size:11px;cursor:pointer}.stage-actions button.primary{background:var(--accent);border-color:var(--accent);color:#06151b;font-weight:800}.stage-actions button:disabled{opacity:.35;cursor:not-allowed}.slide-count{font-size:11px;color:#bfd0e1;font-variant-numeric:tabular-nums;min-width:48px;text-align:center}.stage-body{position:relative;flex:1;min-height:0;background:#050816}.stage-body iframe{width:100%;height:100%;border:0;opacity:1;transition:opacity .28s ease;background:#050816}.stage-body iframe.fade{opacity:0}.progress{height:3px;background:#1a2b40}.progress span{display:block;height:100%;width:0;background:var(--cyan);transition:width .25s ease}.stage-bottom{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:6px 14px;background:#091524;color:#7890a9;font-size:9px}.stage.fullscreen .stage-top{min-height:58px}.toast{position:fixed;right:20px;bottom:20px;z-index:11000;padding:11px 14px;border:1px solid #43d3c255;border-radius:10px;background:#102a39;color:#dffaf5;font-size:12px;display:none}.toast.show{display:block}
@media(max-width:900px){.groups{grid-template-columns:1fr}.configuration{grid-template-columns:1fr}.stage-top{align-items:flex-start}.stage-actions{justify-content:flex-end}.stage-title{font-size:16px}}@media(max-width:600px){.shell{width:calc(100% - 22px);padding-top:17px}.top-actions{width:100%}.top-actions .btn,.top-actions .link{flex:1;text-align:center}.panel{padding:12px}.stage-top{padding:8px 9px;gap:6px}.stage-actions button{padding:8px;font-size:10px}.stage-source{display:none}.stage-title{font-size:13px}}
</style>
</head>
<body>
<main class="shell" id="configShell">
  <header class="top">
    <div><div class="brand">SUPERMERCADO FIGURA • ÁREA ADMINISTRATIVA</div><h1>Modo Apresentação</h1><div class="sub">Monte uma sequência com gráficos individuais das Lojas 1, 2 e 3, comparativos e indicadores administrativos. Cada opção representa um gráfico ou uma área específica de um painel; os dashboards originais permanecem intactos.</div></div>
    <div class="top-actions"><a class="link" href="{{ url_for('area', area='administrativa') }}">← Área administrativa</a></div>
  </header>

  <section class="panel">
    <div class="panel-title"><h2>1. Escolha os gráficos</h2><span class="hint" id="availableCount">{{ total_slides }} opções disponíveis</span></div>
    <div class="toolbar"><input class="search" id="searchSlides" type="search" placeholder="Buscar por loja, setor ou nome do gráfico..."><button class="btn" id="selectAll">Selecionar todos</button><button class="btn" id="clearAll">Limpar seleção</button></div>
    <div class="groups" id="dashboardGroups">
      {% for group in groups %}
      <details class="group" data-group="{{ group.title|e }}" {% if loop.index <= 3 %}open{% endif %}>
        <summary><input class="group-check" type="checkbox" data-group-check="{{ group.slug }}" aria-label="Selecionar todos os gráficos deste painel"><span class="group-name">{{ group.icon }} {{ group.title }}</span><span class="group-meta">{{ group.count }} gráficos</span></summary>
        <div class="options">
          {% for slide in group.slides %}
          <label class="option" data-search="{{ (slide.title ~ ' ' ~ group.title ~ ' ' ~ group.category)|lower|e }}">
            <input type="checkbox" class="slide-check" value="{{ slide.id|e }}">
            <span>{{ slide.title }}<small>{{ group.category }} · {{ group.title }}</small></span>
          </label>
          {% endfor %}
        </div>
      </details>
      {% endfor %}
    </div>
  </section>

  <section class="panel">
    <div class="panel-title"><h2>2. Configure a apresentação</h2><span class="hint">A sequência pode misturar lojas, comparativos e setores.</span></div>
    <div class="configuration">
      <div class="control-box"><label>Modo de navegação</label><div class="modes"><label class="mode"><input type="radio" name="mode" value="automatic" checked> Automático</label><label class="mode"><input type="radio" name="mode" value="manual"> Manual</label></div></div>
      <div class="control-box"><label for="interval">Tempo por gráfico (modo automático)</label><select id="interval"><option value="10">10 segundos</option><option value="15">15 segundos</option><option value="20" selected>20 segundos</option><option value="30">30 segundos</option><option value="45">45 segundos</option><option value="60">60 segundos</option></select></div>
      <div class="control-box"><label for="presentationName">Nome da apresentação salva</label><input id="presentationName" maxlength="80" placeholder="Ex.: Reunião Gerencial Mensal"></div>
    </div>
    <div class="selection"><div class="selection-head"><strong>Ordem dos gráficos selecionados <span id="selectedCount">(0)</span></strong><span class="hint">Use as setas para reorganizar.</span></div><div class="selected-list" id="selectedList"><div class="empty-selection">Selecione os gráficos acima para montar sua sequência.</div></div></div>
    <div class="save-row"><button class="btn primary" id="startPresentation">Iniciar apresentação</button><button class="btn" id="savePresentation">Salvar apresentação</button></div>
    <div class="saved-list" id="savedList"><strong class="hint">Apresentações salvas:</strong>
      {% for saved in saved_presentations %}<span class="saved-item" data-saved-id="{{ saved.id }}"><button class="load-saved" type="button">{{ saved.name|e }} ({{ saved.slide_ids|length }})</button><button class="delete-saved" type="button" title="Excluir">×</button></span>{% else %}<span class="hint" id="noSaved">Nenhuma apresentação salva.</span>{% endfor %}
    </div>
  </section>
  <footer class="foot">Supermercado Figura • Modo Apresentação restrito à Área Administrativa. Os gráficos são carregados dos dashboards publicados no portal.</footer>
</main>

<section class="stage" id="stage" aria-label="Apresentação de gráficos">
  <header class="stage-top">
    <div class="stage-heading"><div class="stage-brand">SUPERMERCADO FIGURA • APRESENTAÇÃO DE RESULTADOS</div><div class="stage-title" id="stageTitle">—</div><div class="stage-source" id="stageSource">—</div></div>
    <div class="stage-actions"><span class="slide-count" id="slideCount">0 / 0</span><button id="prevSlide" title="Anterior (←)">◀ Anterior</button><button id="pauseSlide" class="primary">Pausar</button><button id="nextSlide" title="Próximo (→)">Próximo ▶</button><button id="fullscreenToggle" title="Tela cheia (F)">⛶</button><button id="closeStage" title="Fechar (Esc)">✕</button></div>
  </header>
  <div class="progress"><span id="progressBar"></span></div>
  <div class="stage-body"><iframe id="slideFrame" title="Gráfico da apresentação" allow="fullscreen"></iframe></div>
  <footer class="stage-bottom"><span id="stageModeLabel">MODO AUTOMÁTICO</span><span>← → navegar · Espaço pausar · F tela cheia · Esc sair</span></footer>
</section>
<div class="toast" id="toast"></div>
<script>
const PRESENTATION_GROUPS = {{ groups|tojson }};
const SAVED_PRESENTATIONS = {{ saved_presentations|tojson }};
const CSRF_TOKEN = {{ csrf_token|tojson }};
const API_URL = {{ url_for('api_presentations')|tojson }};
const DASHBOARD_URL_TEMPLATE = {{ url_for('abrir_dashboard', slug='__SLUG__')|tojson }};

const allSlides = PRESENTATION_GROUPS.flatMap(group => group.slides);
const slidesById = new Map(allSlides.map(slide => [slide.id, slide]));
let selectedSlides = [];
let currentIndex = 0;
let timer = null;
let paused = false;
let currentFrameSlug = null;
let pendingFrameLoadCancel = null;
let transitionToken = 0;
let activeMode = 'automatic';
let activeInterval = 20;
const el = id => document.getElementById(id);

function toast(message){const node=el('toast');node.textContent=message;node.classList.add('show');window.setTimeout(()=>node.classList.remove('show'),2800);}
function modeValue(){return document.querySelector('input[name="mode"]:checked')?.value||'automatic';}
function syncChecks(){const selected=new Set(selectedSlides.map(slide=>slide.id));document.querySelectorAll('.slide-check').forEach(input=>{input.checked=selected.has(input.value);});document.querySelectorAll('[data-group-check]').forEach(input=>{const group=PRESENTATION_GROUPS.find(item=>item.slug===input.dataset.groupCheck);if(!group)return;const count=group.slides.filter(slide=>selected.has(slide.id)).length;input.checked=count===group.slides.length&&count>0;input.indeterminate=count>0&&count<group.slides.length;});}
function renderSelected(){el('selectedCount').textContent='('+selectedSlides.length+')';const host=el('selectedList');if(!selectedSlides.length){host.innerHTML='<div class="empty-selection">Selecione os gráficos acima para montar sua sequência.</div>';return;}host.innerHTML='';selectedSlides.forEach((slide,index)=>{const row=document.createElement('div');row.className='selected-row';const num=document.createElement('span');num.className='number';num.textContent=String(index+1).padStart(2,'0');const name=document.createElement('span');name.className='name';name.textContent=slide.title;const small=document.createElement('small');small.textContent=slide.source_title+' · '+slide.category;name.appendChild(small);const up=document.createElement('button');up.className='mini';up.textContent='↑';up.title='Mover para cima';up.disabled=index===0;up.onclick=()=>moveSlide(index,-1);const down=document.createElement('button');down.className='mini';down.textContent='↓';down.title='Mover para baixo';down.disabled=index===selectedSlides.length-1;down.onclick=()=>moveSlide(index,1);const remove=document.createElement('button');remove.className='mini';remove.textContent='×';remove.title='Remover';remove.onclick=()=>removeSlide(index);row.append(num,name,up,down,remove);host.appendChild(row);});}
function moveSlide(index,delta){const target=index+delta;if(target<0||target>=selectedSlides.length)return;const [item]=selectedSlides.splice(index,1);selectedSlides.splice(target,0,item);renderSelected();}
function removeSlide(index){selectedSlides.splice(index,1);syncChecks();renderSelected();}
function addSlide(slide){if(!selectedSlides.some(item=>item.id===slide.id))selectedSlides.push(slide);}
function selectGroup(slug,checked){const group=PRESENTATION_GROUPS.find(item=>item.slug===slug);if(!group)return;if(checked){group.slides.forEach(addSlide);}else{const ids=new Set(group.slides.map(slide=>slide.id));selectedSlides=selectedSlides.filter(slide=>!ids.has(slide.id));}syncChecks();renderSelected();}

document.querySelectorAll('.slide-check').forEach(input=>input.addEventListener('change',()=>{const slide=slidesById.get(input.value);if(!slide)return;if(input.checked)addSlide(slide);else selectedSlides=selectedSlides.filter(item=>item.id!==slide.id);syncChecks();renderSelected();}));
document.querySelectorAll('[data-group-check]').forEach(input=>input.addEventListener('click',event=>{event.stopPropagation();}));
document.querySelectorAll('[data-group-check]').forEach(input=>input.addEventListener('change',()=>selectGroup(input.dataset.groupCheck,input.checked)));
el('selectAll').addEventListener('click',()=>{selectedSlides=allSlides.slice();syncChecks();renderSelected();});
el('clearAll').addEventListener('click',()=>{selectedSlides=[];syncChecks();renderSelected();});
el('searchSlides').addEventListener('input',()=>{const query=el('searchSlides').value.trim().toLocaleLowerCase('pt-BR');document.querySelectorAll('.option').forEach(option=>{option.style.display=option.dataset.search.includes(query)?'flex':'none';});document.querySelectorAll('.group').forEach(group=>{const visible=[...group.querySelectorAll('.option')].some(option=>option.style.display!=='none');group.style.display=visible?'block':'none';if(query&&visible)group.open=true;});});

function restoreSelection(ids){selectedSlides=(ids||[]).map(id=>slidesById.get(id)).filter(Boolean);syncChecks();renderSelected();}
function currentModeConfig(){activeMode=modeValue();activeInterval=Math.max(5,Math.min(120,Number(el('interval').value)||20));}
async function savePresentation(){if(!selectedSlides.length){toast('Selecione ao menos um gráfico.');return;}const name=el('presentationName').value.trim();if(!name){toast('Informe um nome para salvar.');el('presentationName').focus();return;}currentModeConfig();const payload={name:name,slide_ids:selectedSlides.map(slide=>slide.id),interval_seconds:activeInterval,mode:activeMode};try{const response=await fetch(API_URL,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':CSRF_TOKEN},body:JSON.stringify(payload)});const result=await response.json();if(!response.ok)throw new Error(result.error||'Não foi possível salvar.');const host=el('savedList');const noSaved=el('noSaved');if(noSaved)noSaved.remove();const item=document.createElement('span');item.className='saved-item';item.dataset.savedId=result.id;const load=document.createElement('button');load.className='load-saved';load.type='button';load.textContent=result.name+' ('+result.slide_ids.length+')';const del=document.createElement('button');del.className='delete-saved';del.type='button';del.title='Excluir';del.textContent='×';item.append(load,del);host.appendChild(item);SAVED_PRESENTATIONS.push(result);el('presentationName').value='';toast('Apresentação salva.');}catch(error){toast(error.message||'Erro ao salvar apresentação.');}}
el('savePresentation').addEventListener('click',savePresentation);
el('savedList').addEventListener('click',async event=>{const item=event.target.closest('.saved-item');if(!item)return;const id=Number(item.dataset.savedId);const saved=SAVED_PRESENTATIONS.find(entry=>Number(entry.id)===id);if(event.target.closest('.load-saved')){if(!saved)return;restoreSelection(saved.slide_ids);el('presentationName').value=saved.name;el('interval').value=String(saved.interval_seconds||20);const radio=document.querySelector('input[name="mode"][value="'+(saved.mode||'automatic')+'"]');if(radio)radio.checked=true;toast('Apresentação carregada.');}else if(event.target.closest('.delete-saved')){if(!confirm('Excluir a apresentação "'+(saved?.name||'')+'"?'))return;try{const response=await fetch(API_URL+'/'+id,{method:'DELETE',credentials:'same-origin',headers:{'X-CSRF-Token':CSRF_TOKEN}});const data=await response.json();if(!response.ok)throw new Error(data.error||'Não foi possível excluir.');item.remove();const index=SAVED_PRESENTATIONS.findIndex(entry=>Number(entry.id)===id);if(index>=0)SAVED_PRESENTATIONS.splice(index,1);if(!SAVED_PRESENTATIONS.length){const label=document.createElement('span');label.className='hint';label.id='noSaved';label.textContent='Nenhuma apresentação salva.';el('savedList').appendChild(label);}toast('Apresentação excluída.');}catch(error){toast(error.message||'Erro ao excluir.');}}});

const stage=el('stage'),frame=el('slideFrame');
function updateStageChrome(){const slide=selectedSlides[currentIndex];if(!slide)return;el('stageTitle').textContent=slide.title;el('stageSource').textContent=slide.source_title+' · '+slide.category;el('slideCount').textContent=(currentIndex+1)+' / '+selectedSlides.length;el('progressBar').style.width=((currentIndex+1)/selectedSlides.length*100)+'%';el('stageModeLabel').textContent=activeMode==='automatic'?'MODO AUTOMÁTICO · '+activeInterval+' SEGUNDOS':'MODO MANUAL';el('prevSlide').disabled=currentIndex===0;el('nextSlide').disabled=currentIndex===selectedSlides.length-1&&activeMode==='manual';el('pauseSlide').disabled=activeMode!=='automatic';el('pauseSlide').textContent=activeMode==='manual'?'Manual':(paused?'Continuar':'Pausar');}
function cloneValue(value){if(value===null||value===undefined||typeof value!=='object')return value;if(ArrayBuffer.isView(value))return Array.from(value);if(Array.isArray(value))return value.map(cloneValue);const output={};Object.keys(value).forEach(key=>{const item=value[key];if(typeof item!=='function')output[key]=cloneValue(item);});return output;}
function layoutKey(axisRef,type){return type+'axis'+(axisRef&&axisRef!==type?axisRef.slice(1):'');}
function mapAxisReference(reference,selectedRef,type){if(!reference)return reference;const match=String(reference).match(/^([xy]\d*)(?:\s+domain)?$/);if(!match)return reference;if(match[1]===selectedRef){return type+(String(reference).endsWith(' domain')?' domain':'');}return null;}
function annotationForSlide(annotation,slide){const xref=annotation.xref||'paper',yref=annotation.yref||'paper';let mappedX=xref,mappedY=yref;let keep=true;if(xref!=='paper'){mappedX=mapAxisReference(xref,slide.xaxis_ref,'x');if(!mappedX)keep=false;}if(yref!=='paper'){mappedY=mapAxisReference(yref,slide.yaxis_ref,'y');if(!mappedY)keep=false;}if(xref==='paper'&&yref==='paper')keep=false;if(!keep)return null;return Object.assign({},annotation,{xref:mappedX,yref:mappedY});}
function shapeForSlide(shape,slide){const xref=shape.xref||'x',yref=shape.yref||'y';let mappedX=xref,mappedY=yref;let keep=true;if(xref!=='paper'){mappedX=mapAxisReference(xref,slide.xaxis_ref,'x');if(!mappedX)keep=false;}if(yref!=='paper'){mappedY=mapAxisReference(yref,slide.yaxis_ref,'y');if(!mappedY)keep=false;}if(!keep)return null;return Object.assign({},shape,{xref:mappedX,yref:mappedY});}
function presentationFigure(sourceDiv,slide,win){const allData=sourceDiv.data||[];const allLayout=cloneValue(sourceDiv.layout||{});const indexes=Array.isArray(slide.trace_indexes)?slide.trace_indexes:[];let data=indexes.length?indexes.map(index=>cloneValue(allData[index])).filter(Boolean):allData.map(cloneValue);let layout=allLayout;
 if(slide.kind==='cartesian'){const xKey=layoutKey(slide.xaxis_ref,'x'),yKey=layoutKey(slide.yaxis_ref,'y');const xAxis=cloneValue(allLayout[xKey]||{}),yAxis=cloneValue(allLayout[yKey]||{});Object.keys(layout).forEach(key=>{if(/^xaxis\d*$/.test(key)||/^yaxis\d*$/.test(key))delete layout[key];});['anchor','matches','overlaying','scaleanchor','scaleratio','position'].forEach(key=>{delete xAxis[key];delete yAxis[key];});xAxis.domain=[0.05,0.98];xAxis.anchor='y';yAxis.domain=[0.08,0.90];yAxis.anchor='x';layout.xaxis=xAxis;layout.yaxis=yAxis;data=data.map(trace=>{trace.xaxis='x';trace.yaxis='y';return trace;});layout.annotations=(allLayout.annotations||[]).map(annotation=>annotationForSlide(annotation,slide)).filter(Boolean);layout.shapes=(allLayout.shapes||[]).map(shape=>shapeForSlide(shape,slide)).filter(Boolean);}
 else if(slide.kind==='domain'){Object.keys(layout).forEach(key=>{if(/^xaxis\d*$/.test(key)||/^yaxis\d*$/.test(key))delete layout[key];});data=data.map(trace=>{if(trace.domain&&Array.isArray(trace.domain.y)){trace.domain.y=slide.domain_type==='table'?[0.05,0.94]:[0.14,0.88];}return trace;});layout.annotations=(allLayout.annotations||[]).filter(annotation=>(annotation.xref||'paper')==='paper'&&(annotation.yref||'paper')==='paper'&&String(annotation.text||'').length<150).slice(0,1);layout.shapes=[];}
 else {layout.annotations=(layout.annotations||[]).filter(annotation=>annotation&&String(annotation.text||'').length<150);}
 layout.height=Math.max(480,(win.innerHeight||800)-12);layout.width=win.innerWidth||1280;layout.autosize=true;layout.margin=Object.assign({l:65,r:35,t:35,b:65},layout.margin||{});layout.margin.t=35;layout.paper_bgcolor=layout.paper_bgcolor||'#050816';layout.plot_bgcolor=layout.plot_bgcolor||'#050816';layout.showlegend=data.some(trace=>trace.showlegend!==false&&trace.name);delete layout.title;return {data,layout};}
async function applySlideToFrame(slide,token){const win=frame.contentWindow,doc=frame.contentDocument;if(!win||!doc)throw new Error('Não foi possível acessar o gráfico.');let root=doc.getElementById('sf-presentation-root');if(!root){root=doc.createElement('div');root.id='sf-presentation-root';doc.body.appendChild(root);doc.body.classList.add('sf-presentation-mode');const style=doc.createElement('style');style.id='sf-presentation-style';style.textContent='html,body{margin:0!important;width:100%!important;height:100%!important;overflow:hidden!important;background:#050816!important}body.sf-presentation-mode>*:not(#sf-presentation-root){display:none!important}#sf-presentation-root{position:fixed;inset:0;z-index:2147483647;display:block!important;width:100vw;height:100vh;background:#050816}#sf-presentation-plot{width:100%;height:100%;min-height:100%;}#sf-presentation-empty{height:100%;display:grid;place-items:center;color:#dce8f4;font:600 24px Inter,Segoe UI,Arial,sans-serif;text-align:center;padding:30px}';doc.head.appendChild(style);}if(slide.kind==='empty'){root.innerHTML='<div id="sf-presentation-empty">Este gráfico não possui dados disponíveis no painel atual.</div>';return;}if(slide.presentation_tab&&typeof win.SFPrepareChartForPresentation==='function'){await win.SFPrepareChartForPresentation(slide.presentation_tab);}const started=Date.now();let sourceDiv=null;while(Date.now()-started<18000){sourceDiv=doc.getElementById(slide.graph_id);if(sourceDiv&&win.Plotly&&sourceDiv.data&&sourceDiv.data.length&&sourceDiv._fullLayout)break;await new Promise(resolve=>setTimeout(resolve,180));if(token!==transitionToken)return;}if(token!==transitionToken)return;if(!sourceDiv||!win.Plotly||!sourceDiv.data||!sourceDiv.data.length)throw new Error('O gráfico ainda não ficou disponível neste dashboard.');let plot=doc.getElementById('sf-presentation-plot');if(!plot){root.innerHTML='';plot=doc.createElement('div');plot.id='sf-presentation-plot';root.appendChild(plot);}try{if(win.Plotly.purge)win.Plotly.purge(plot);}catch(_){}const figure=presentationFigure(sourceDiv,slide,win);await win.Plotly.newPlot(plot,figure.data,figure.layout,{responsive:true,displayModeBar:false,scrollZoom:true,doubleClick:'reset'});if(token!==transitionToken)return;try{win.Plotly.Plots.resize(plot);}catch(_){} }
function stopTimer(){if(timer!==null){window.clearTimeout(timer);timer=null;}}
function startTimer(){stopTimer();if(activeMode!=='automatic'||paused||selectedSlides.length<2)return;timer=window.setTimeout(async()=>{timer=null;if(activeMode!=='automatic'||paused||!stage.classList.contains('active'))return;currentIndex=currentIndex>=selectedSlides.length-1?0:currentIndex+1;await showSlide(currentIndex);if(activeMode==='automatic'&&!paused&&stage.classList.contains('active'))startTimer();},activeInterval*1000);}
async function loadDashboard(slide,token){if(pendingFrameLoadCancel)pendingFrameLoadCancel();return new Promise((resolve,reject)=>{let settled=false;let cancel=null;const finish=(error)=>{if(settled)return;settled=true;window.clearTimeout(timeout);frame.onload=null;frame.onerror=null;if(pendingFrameLoadCancel===cancel)pendingFrameLoadCancel=null;if(error)reject(error);else resolve();};cancel=()=>finish(new Error('Navegação substituída.'));pendingFrameLoadCancel=cancel;const timeout=window.setTimeout(()=>finish(new Error('O dashboard demorou demais para carregar. Tente novamente.')),45000);frame.onload=()=>{if(token!==transitionToken){finish(new Error('Navegação substituída.'));return;}finish();};frame.onerror=()=>finish(new Error('Não foi possível carregar o dashboard selecionado.'));frame.src=DASHBOARD_URL_TEMPLATE.replace('__SLUG__',encodeURIComponent(slide.slug));});}
async function showSlide(index){if(!selectedSlides.length)return false;currentIndex=Math.max(0,Math.min(index,selectedSlides.length-1));const slide=selectedSlides[currentIndex];const token=++transitionToken;stopTimer();updateStageChrome();frame.classList.add('fade');await new Promise(resolve=>setTimeout(resolve,170));if(token!==transitionToken)return false;try{if(currentFrameSlug!==slide.slug){await loadDashboard(slide,token);if(token!==transitionToken)return false;currentFrameSlug=slide.slug;}await applySlideToFrame(slide,token);if(token!==transitionToken)return false;frame.classList.remove('fade');updateStageChrome();return true;}catch(error){if(token===transitionToken){frame.classList.remove('fade');if(error.message!=='Navegação substituída.')toast(error.message||'Falha ao exibir gráfico.');}return false;}}
async function startPresentation(){if(!selectedSlides.length){toast('Selecione ao menos um gráfico para iniciar.');return;}currentModeConfig();currentIndex=0;paused=activeMode==='manual';stage.classList.add('active');el('configShell').style.visibility='hidden';updateStageChrome();let fullscreenRequest=null;try{if(!document.fullscreenElement&&document.documentElement.requestFullscreen)fullscreenRequest=document.documentElement.requestFullscreen().catch(()=>{});}catch(_){}const shown=await showSlide(0);if(activeMode==='automatic'){paused=false;updateStageChrome();if(shown)startTimer();}if(fullscreenRequest)await fullscreenRequest;}
function closePresentation(){stopTimer();transitionToken++;if(pendingFrameLoadCancel)pendingFrameLoadCancel();stage.classList.remove('active');el('configShell').style.visibility='visible';if(document.fullscreenElement&&document.exitFullscreen)document.exitFullscreen().catch(()=>{});currentFrameSlug=null;frame.onload=null;frame.onerror=null;frame.src='about:blank';}
function togglePause(){if(activeMode!=='automatic')return;paused=!paused;updateStageChrome();if(paused)stopTimer();else startTimer();}
async function navigateSlide(index){const shown=await showSlide(index);if(activeMode==='automatic'&&!paused&&stage.classList.contains('active'))startTimer();return shown;}
function nextSlide(){if(!selectedSlides.length)return;let target=currentIndex;if(currentIndex>=selectedSlides.length-1){if(activeMode==='automatic')target=0;else return;}else target++;navigateSlide(target);}
function prevSlide(){if(currentIndex>0)navigateSlide(currentIndex-1);}
el('startPresentation').addEventListener('click',startPresentation);el('prevSlide').addEventListener('click',prevSlide);el('nextSlide').addEventListener('click',nextSlide);el('pauseSlide').addEventListener('click',togglePause);el('closeStage').addEventListener('click',closePresentation);el('fullscreenToggle').addEventListener('click',async()=>{try{if(!document.fullscreenElement)await document.documentElement.requestFullscreen();else await document.exitFullscreen();}catch(_){}});
document.addEventListener('fullscreenchange',()=>{if(stage.classList.contains('active'))stage.classList.toggle('fullscreen',Boolean(document.fullscreenElement));});
document.addEventListener('keydown',event=>{if(!stage.classList.contains('active'))return;if(['INPUT','SELECT','TEXTAREA'].includes(document.activeElement?.tagName))return;if(event.key==='Escape'){closePresentation();}else if(event.key==='ArrowRight'){event.preventDefault();nextSlide();}else if(event.key==='ArrowLeft'){event.preventDefault();prevSlide();}else if(event.key===' '){event.preventDefault();togglePause();}else if(event.key.toLowerCase()==='f'){el('fullscreenToggle').click();}});
</script>
</body>
</html>"""
