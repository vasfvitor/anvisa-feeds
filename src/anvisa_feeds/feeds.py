"""Build the static site: one Atom feed and one HTML page per subfila, plus an index.

Feeds are regenerated from the last N snapshots on every build. An entry is one subfila on
one day and lists that day's events; only the newest entry also carries the queue as it
stands, so a feed stays small however long the window. Snapshots are read one day at a time.

The HTML is deliberately plain: one inline style sheet, one short inline script that only adds
filtering on top of a page that already works without it, no external assets.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata
from datetime import date, datetime
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

from . import __version__, ritmo
from .crawl import describe, load_catalog, load_meta, load_snapshot, snapshot_days
from .diff import diff_snapshots, summary
from .situacao import Dcb, Situacao

ATOM = "http://www.w3.org/2005/Atom"
SITEMAP = "http://www.sitemaps.org/schemas/sitemap/0.9"
SITE_NAME = "Filas de análise da ANVISA"
REPO_URL = "https://github.com/vasfvitor/anvisa-feeds"
# a reader's other way to report a problem, besides .github/ISSUE_TEMPLATE/problema.yml
RELATO_EMAIL = "ajuda@abelhaninja.de"
FILTER_MIN_ROWS = 12  # below this a filter box is noise
META_SCHEMA_VERSION = 1  # meta.json, the hub's contract (AGENTS.md)
FOLD_MOVED_ABOVE = 8  # more position changes than this fold into a <details>
# the footer's data sentence: what is the ANVISA's and what is computed here
PROVENANCE = (
    "Dados da ANVISA (API Consultas Externas): as filas como a ANVISA publica; o que "
    "entrou, saiu e mudou de posição entre uma coleta e a anterior é calculado aqui. "
    "Não substitui a consulta oficial em consultas.anvisa.gov.br."
)
# ritmo.html shows numbers of its own: its footer names them (the rules are on the page)
RITMO_PROVENANCE = (
    "Dados da ANVISA (API Consultas Externas): as filas como a ANVISA publica; as saídas por "
    "semana, a parte “do começo” e a situação de cada subfila são calculadas aqui, a partir das "
    "coletas, pelas regras acima. Não substitui a consulta oficial em consultas.anvisa.gov.br."
)

# A small, intentional palette: one accent, two semantic colours for entered/left, the rest
# greys. Variables so dark mode is one block, not a second style sheet.
CSS = """
:root{--bg:#fff;--fg:#1d1d1f;--muted:#6b7280;--line:#e5e7eb;--soft:#f6f7f9;--accent:#1d4ed8;
--up:#15803d;--down:#b91c1c;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#111214;--fg:#e7e7ea;--muted:#9ca3af;
--line:#2a2c31;--soft:#1a1c20;--accent:#7aa2ff;--up:#4ade80;--down:#f87171}}
*{box-sizing:border-box}html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif;font-variant-numeric:tabular-nums}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
.wrap{max-width:64rem;margin:0 auto;padding:0 1rem}
.site{border-bottom:1px solid var(--line)}.site .wrap{display:flex;flex-wrap:wrap;gap:.5rem 1.5rem;
align-items:baseline;padding:.75rem 1rem}.site .name{font-weight:600;color:var(--fg)}
.site nav{margin-left:auto;display:flex;flex-wrap:wrap;gap:.25rem 1rem;font-size:.9em}
.site nav a{white-space:nowrap}
main{padding:1.25rem 0 2rem}
h1{font-size:1.5rem;line-height:1.25;margin:.25rem 0 .5rem;font-weight:650;letter-spacing:-.01em}
h2{font-size:1.05rem;margin:2rem 0 .5rem;padding-bottom:.25rem;border-bottom:1px solid var(--line)}
h3{font-size:.95rem;margin:1.25rem 0 .25rem;color:var(--muted);font-weight:600}
p{margin:.5rem 0}code{font:.92em var(--mono)}
.crumbs{font-size:.85em;color:var(--muted);margin:0 0 .25rem}.crumbs a{color:var(--muted)}
.crumbs span{margin:0 .35em}
.meta{color:var(--muted);font-size:.9em;display:flex;flex-wrap:wrap;gap:.35rem .75rem;
align-items:center}
.pill{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:.1rem .6rem;
font-size:.85em;color:var(--accent);background:var(--soft)}.pill:hover{text-decoration:none;
border-color:var(--accent)}
.box.warn{border-left-color:var(--down);font-weight:600}
.box{background:var(--soft);border-left:3px solid var(--accent);padding:.75rem 1rem;margin:1rem 0;
border-radius:0 4px 4px 0}
.lead{font-size:1.05em;max-width:46rem}
.toc{display:flex;flex-wrap:wrap;gap:.35rem .5rem;margin:1rem 0;font-size:.9em}
.toc a{border:1px solid var(--line);border-radius:4px;padding:.15rem .5rem;color:var(--fg)}
.toc a:hover{border-color:var(--accent);text-decoration:none}.toc .n{color:var(--muted);
margin-left:.35em}
.filter{display:none;width:100%;max-width:28rem;margin:.75rem 0;padding:.45rem .65rem;font:inherit;
color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:4px}
.filter:focus{outline:2px solid var(--accent);outline-offset:1px;border-color:transparent}
.js .filter{display:block}.hint{color:var(--muted);font-size:.85em;margin:.25rem 0 0}
ul.filas{list-style:none;margin:0;padding:0}
ul.filas li{display:flex;gap:.75rem;align-items:baseline;padding:.3rem 0;
border-bottom:1px solid var(--line)}
ul.filas li:last-child{border-bottom:0}ul.filas .t{flex:1;min-width:0}
ul.filas .n{min-width:9ch;text-align:right;color:var(--fg);font-size:.9em;white-space:nowrap}
ul.filas .n.zero{color:var(--muted)}ul.filas .feed{font-size:.85em;color:var(--muted)}
ul.filas .feed:hover{color:var(--accent)}
.hide{display:none!important}
ul.events{list-style:none;padding:0;margin:.5rem 0}ul.events li{padding:.2rem 0 .2rem 1.4rem;
position:relative}
ul.events li::before{position:absolute;left:0;font:600 .9em var(--mono);color:var(--muted)}
ul.events .entered::before{content:"+";color:var(--up)}ul.events .left::before{content:"−";
color:var(--down)}
ul.events .moved::before{content:"↕"}ul.events small{color:var(--muted)}
details{margin:.5rem 0}summary{cursor:pointer;color:var(--muted)}summary:hover{color:var(--fg)}
ul.days{list-style:none;padding:0;margin:0}
ul.days>li{padding:.25rem 0;border-bottom:1px solid var(--line)}
ul.days details{margin:0}ul.days summary{color:var(--fg)}ul.days .quiet{color:var(--muted)}
ul.days b{font-weight:600;margin-right:.5em}.copy{cursor:pointer;font:inherit;font-size:.85em}
.copy.done{color:var(--up);border-color:var(--up)}
table.queue{width:100%;border-collapse:collapse;margin:.5rem 0 1rem;font-size:.95em}
table.queue caption{text-align:left;font-weight:600;padding:.5rem 0;caption-side:top}
table.queue th{text-align:left;font-weight:600;color:var(--muted);font-size:.85em;
border-bottom:1px solid var(--line);padding:.35rem .5rem .35rem 0}
table.queue td{padding:.35rem .5rem .35rem 0;border-bottom:1px solid var(--line);vertical-align:top}
table.queue td:first-child,table.queue th:first-child{text-align:right;color:var(--muted);width:4ch;
padding-right:.75rem}table.queue td.p{white-space:nowrap}table.queue td.d{white-space:nowrap;
color:var(--muted)}
.scroll{overflow-x:auto}
table.queue.cmed td:first-child,table.queue.cmed th:first-child,table.queue.ritmo td:first-child,
table.queue.ritmo th:first-child{text-align:left;color:var(--fg);width:auto;padding-right:.5rem}
table.queue.ritmo td:first-child small{display:block;color:var(--muted)}
table.queue.ritmo .n{text-align:right;white-space:nowrap}table.queue.ritmo td.p{color:var(--muted)}
.ritmo-linha{color:var(--muted);font-size:.9em}
table.queue.cmed td:not(.p):not(.d){min-width:7rem}
h1,ul.filas .t{overflow-wrap:anywhere}
.empty{color:var(--muted);font-style:italic}
footer{border-top:1px solid var(--line);color:var(--muted);font-size:.85em;padding:1rem 0 2rem}
footer p{margin:.25rem 0}
.relato{color:var(--muted);font-size:.85em;margin-top:1.5rem}
.entry{margin:1.5rem 0}
@media(max-width:40rem){table.queue td.d,table.queue th.d{display:none}h1{font-size:1.3rem}}
""".strip()

# Progressive enhancement only: the pages work without this. It reveals the filter boxes,
# filters rows/items by text, hides groups and sections left empty, and keeps a count.
JS = """
document.documentElement.classList.add('js');
document.querySelectorAll('input.filter').forEach(function(inp){
  var root=document.querySelector(inp.dataset.target), hint=inp.nextElementSibling;
  var items=Array.prototype.slice.call(root.querySelectorAll(inp.dataset.items));
  var norm=function(s){return s.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').toLowerCase();};
  var texts=items.map(function(el){return norm(el.textContent);});
  inp.addEventListener('input',function(){
    var q=norm(inp.value.trim()), shown=0;
    items.forEach(function(el,i){var ok=!q||texts[i].indexOf(q)>-1;
el.classList.toggle('hide',!ok);shown+=ok;});
    root.querySelectorAll('[data-group]').forEach(function(g){
      g.classList.toggle('hide',!g.querySelector(inp.dataset.items+':not(.hide)'));});
    if(hint)hint.textContent=q?shown+' de '+items.length:'';
  });
});
if(navigator.clipboard)document.querySelectorAll('button.copy').forEach(function(b){
  b.hidden=false;b.addEventListener('click',function(){
    navigator.clipboard.writeText(b.dataset.copy).then(function(){
      b.textContent='Copiado';b.classList.add('done');});});});
document.addEventListener('keydown',function(e){
  var f=document.querySelector('input.filter');
  if(f&&e.key==='/'&&document.activeElement!==f){e.preventDefault();f.focus();}});
""".strip()


def tag_uri(base_tag: str, *parts: str) -> str:
    return f"tag:{base_tag}:" + "/".join(parts)


def slug(text: str) -> str:
    """ASCII anchor id: 'Dispositivos Médicos' → 'dispositivos-medicos'."""
    ascii_ = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_.lower()).strip("-") or "x"


def q(s: str) -> str:
    return html.escape(s, quote=True)


def relato_urls(pagina: str, item: str = "", titulo: str = "") -> tuple[str, str]:
    """The two ways to report a problem with a page, as (GitHub issue form, mailto), both
    prefilled: `pagina` is the page's canonical URL, `item` what it is about with its identifier
    ("subfila 167 (Registro de Medicamentos)"), empty on a page not about one item, and `titulo`
    the page title, used for the subject when there is no item. Every value is percent-encoded
    (spaces as %20, like encodeURIComponent); escape the result with q() inside an attribute."""
    return relato_links(pagina, item, f"Problema em {item or titulo}")


def _enc(s: str) -> str:
    return quote(s, safe="")


# the fixed parts of both links, encoded once (percent-encoding is per character, so encoding
# the parts apart and joining them equals encoding the whole)
_ISSUE_TITLE = f"{REPO_URL}/issues/new?template=problema.yml&title="
_MAILTO_SUBJECT = f"mailto:{RELATO_EMAIL}?subject="
_CORPO_PAGINA, _CORPO_ITEM, _CORPO_FIM = map(
    _enc,
    (
        "Página: ",
        "\r\nItem: ",
        "\r\n\r\nO que está errado:\r\n\r\nO que a fonte oficial mostra (link):\r\n",
    ),
)


def relato_links(pagina: str, item: str, assunto: str) -> tuple[str, str]:
    """relato_urls with the issue title and e-mail subject given whole. The mail body breaks
    lines with CRLF, as RFC 6068 asks."""
    pagina, item, assunto = _enc(pagina), _enc(item), _enc(assunto)
    return (
        f"{_ISSUE_TITLE}{assunto}&pagina={pagina}&item={item}",
        f"{_MAILTO_SUBJECT}{assunto}&body={_CORPO_PAGINA}{pagina}{_CORPO_ITEM}{item}{_CORPO_FIM}",
    )


def relato(pagina: str, item: str) -> str:
    """The full sentence, after the data of a page about one item."""
    issue, mailto = relato_urls(pagina, item)
    return (
        f'<p class="relato">Encontrou um erro? <a href="{q(issue)}">Abra um relato no GitHub</a> '
        f'(precisa de conta) ou <a href="{q(mailto)}">escreva para {RELATO_EMAIL}</a>. O relato '
        "no GitHub é público: não inclua dados pessoais.</p>"
    )


def relato_rodape(pagina: str, titulo: str) -> str:
    """The footer's short form, on every page: the page URL prefilled, no item."""
    issue, mailto = relato_urls(pagina, titulo=titulo)
    return _rodape_html(q(issue), q(mailto))


def _rodape_html(issue: str, mailto: str) -> str:
    """The footer sentence around two hrefs already escaped for HTML or XML."""
    return (
        f'Encontrou um erro? <a href="{issue}">Relato no GitHub</a> (público: não inclua dados '
        f'pessoais) ou <a href="{mailto}">{RELATO_EMAIL}</a>.'
    )


# The report links of the feed pages (feed.xsl), as XSLT attribute value templates. XSLT 1.0
# cannot percent-encode, so the feed's self URL goes through the `troca` template, which escapes
# ":" and "/"; a self URL holds no other character a query must escape (test_relato.py checks
# every feed). The item is left empty and the subject is fixed.
_PAGINA, _ASSUNTO = "\x00pagina\x00", "\x00assunto\x00"
ASSUNTO_FEED_FILA = "Problema num feed de fila"
ASSUNTO_FEED = "Problema num feed"


def _xsl_href(url: str) -> str:
    return q(url).replace(_enc(_PAGINA), "{$pagina}").replace(_enc(_ASSUNTO), "{$assunto}")


def _xsl_troca(var: str, origem: str, de: str, para: str) -> str:
    return (
        f'<xsl:variable name="{var}"><xsl:call-template name="troca">'
        f'<xsl:with-param name="s" select="{origem}"/>'
        f'<xsl:with-param name="de" select="\'{de}\'"/>'
        f'<xsl:with-param name="para" select="\'{para}\'"/>'
        "</xsl:call-template></xsl:variable>"
    )


_issue_xsl, _mailto_xsl = relato_links(_PAGINA, "", _ASSUNTO)
FEED_XSL_RELATO = (
    '<xsl:variable name="self" select="atom:feed/atom:link[@rel=\'self\']/@href"/>'
    + _xsl_troca("sem_dois_pontos", "$self", ":", _enc(":"))
    + _xsl_troca("pagina", "$sem_dois_pontos", "/", _enc("/"))
    + '<xsl:variable name="assunto"><xsl:choose>'
    f"<xsl:when test=\"contains($self, '/fila/')\">{_enc(ASSUNTO_FEED_FILA)}</xsl:when>"
    f"<xsl:otherwise>{_enc(ASSUNTO_FEED)}</xsl:otherwise></xsl:choose></xsl:variable>"
    f'<footer><div class="wrap"><p>{_rodape_html(_xsl_href(_issue_xsl), _xsl_href(_mailto_xsl))}'
    "</p></div></footer>"
)

# replaces each `de` in `s` with `para`; feed.xsl's report links call it on the self URL
_XSL_TROCA_TEMPLATE = """<xsl:template name="troca">
<xsl:param name="s"/><xsl:param name="de"/><xsl:param name="para"/>
<xsl:choose>
<xsl:when test="contains($s, $de)">
<xsl:value-of select="substring-before($s, $de)"/><xsl:value-of select="$para"/>
<xsl:call-template name="troca">
<xsl:with-param name="s" select="substring-after($s, $de)"/>
<xsl:with-param name="de" select="$de"/><xsl:with-param name="para" select="$para"/>
</xsl:call-template>
</xsl:when>
<xsl:otherwise><xsl:value-of select="$s"/></xsl:otherwise>
</xsl:choose>
</xsl:template>"""

FEED_XSL = f"""<?xml version="1.0" encoding="utf-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
  xmlns:atom="http://www.w3.org/2005/Atom" exclude-result-prefixes="atom">
<xsl:output method="html" encoding="utf-8" indent="yes"/>
<xsl:template match="/">
<html lang="pt-BR"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title><xsl:value-of select="atom:feed/atom:title"/></title>
<style>{CSS}</style></head>
<body>
<header class="site"><div class="wrap"><a class="name" href="../index.html">{SITE_NAME}</a>
<nav><a href="../index.html">Todas as filas</a></nav></div></header>
<main class="wrap">
<h1><xsl:value-of select="atom:feed/atom:title"/></h1>
<div class="box"><strong>Isto é um feed Atom.</strong> Para receber as mudanças desta fila, copie o
endereço desta página e cole no seu leitor de feeds (Feedly, Inoreader, NetNewsWire, Thunderbird…).
A versão para ler no navegador está em
<a><xsl:attribute name="href">
<xsl:value-of select="atom:feed/atom:link[@rel='alternate']/@href"/>
</xsl:attribute>página da fila</a>.</div>
<h2>Entradas do feed</h2>
<ul class="days">
<xsl:for-each select="atom:feed/atom:entry">
<li><a><xsl:attribute name="href">
<xsl:value-of select="atom:link[@rel='alternate']/@href"/></xsl:attribute>
<xsl:value-of select="atom:title"/></a></li>
</xsl:for-each>
</ul>
<p class="hint">O conteúdo de cada entrada aparece no seu leitor de feeds;
no navegador, abra a página da fila.</p>
</main>
{FEED_XSL_RELATO}
</body></html>
</xsl:template>
{_XSL_TROCA_TEMPLATE}
</xsl:stylesheet>
"""


def data_br(d: date | datetime) -> str:
    """A date as public text shows it: DD/MM/AAAA. Machine fields (Atom ids and <updated>,
    JSON, the sitemap) stay ISO."""
    return d.strftime("%d/%m/%Y")


# a subfila's diff with no earlier collection of it to compare with: not "sem mudanças"
SEM_BASE = "sem coleta anterior desta subfila para comparar"


def comparacao(dia: date, base: date | None, events: list[dict]) -> tuple[str, str]:
    """What a day's diff compares, as (head, tail): ("Coleta de 25/11/2026", " contra a de
    24/11/2026: 1 saiu"). When the two collections are not consecutive days (the crawl or this
    subfila failed in between), the tail says how many days the comparison spans. `base` None:
    no earlier collection of the subfila, so nothing is compared."""
    head = f"Coleta de {data_br(dia)}"
    if base is None:
        return head, f", {SEM_BASE}"
    tail = f" contra a de {data_br(base)}"
    dias = (dia - base).days
    if dias > 1:
        tail += f" (a comparação cobre {dias} dias: esta subfila não foi coletada entre as duas)"
    return head, f"{tail}: {summary(events)}"


def entry_title(dia: date, base: date | None, events: list[dict]) -> str:
    """A feed entry's title: the day and its summary; the base day only when it is not the day
    before, and no "sem mudanças" when there was nothing to compare with."""
    if base is None:
        return f"{data_br(dia)}: {SEM_BASE}"
    contra = f" (contra a coleta de {data_br(base)})" if (dia - base).days > 1 else ""
    return f"{data_br(dia)}{contra}: {summary(events)}"


def events_html(
    events: list[dict],
    queue: list[dict] | None = None,
    queue_day: date | None = None,
    *,
    day: date,
    base: date | None,
) -> str:
    """The events of `day`, against the collection of `base`, as HTML; with `queue`, the queue
    collected on `queue_day` after them. This goes into the Atom entry as well as the page, so it
    stays semantic HTML that reads fine unstyled."""
    out = ["<p>", html.escape("".join(comparacao(day, base, events))), "</p>"]
    # entries and exits are the news; position changes are mostly the queue closing a gap,
    # so they fold away when there are many (a reader without CSS/JS still shows them all)
    changes = [e for e in events if e["type"] != "moved"]
    moved = [e for e in events if e["type"] == "moved"]
    if changes:
        out.append('<ul class="events">' + "".join(event_li(e) for e in changes) + "</ul>")
    if moved:
        items = '<ul class="events">' + "".join(event_li(e) for e in moved) + "</ul>"
        if len(moved) > FOLD_MOVED_ABOVE:
            items = f"<details><summary>{len(moved)} mudaram de posição</summary>{items}</details>"
        out.append(items)
    if queue is not None:
        assert queue_day is not None
        out.append(queue_html(queue, queue_day))
    return "".join(out)


def event_li(e: dict) -> str:
    p = f"<code>{html.escape(e['processo'] or '?')}</code>"
    if e["expediente"]:
        p += f" <small>exp. {html.escape(e['expediente'])}</small>"
    if e["type"] == "entered":
        return f'<li class="entered">{p}: entrou na posição {e["para"]}</li>'
    if e["type"] == "left":
        return f'<li class="left">{p}: saiu da fila (estava na posição {e["de"]})</li>'
    return f'<li class="moved">{p}: {e["de"]} → {e["para"]}</li>'


def history_html(days_events: list[tuple[date, date | None, list[dict]]]) -> str:
    """Earlier days on the page, newest first: what each compares and its summary, and
    entries/exits on demand. Position changes are only counted; the feed has them in full."""
    if not days_events:
        return ""
    out = ["<h2>Dias anteriores</h2>", '<ul class="days">']
    for day, base, events in reversed(days_events):
        changes = [e for e in events if e["type"] != "moved"]
        head, tail = comparacao(day, base, events)
        label = f"<b>{html.escape(head)}</b>{html.escape(tail.lstrip())}"  # b has a margin
        if changes:
            items = '<ul class="events">' + "".join(event_li(e) for e in changes) + "</ul>"
            out.append(f"<li><details><summary>{label}</summary>{items}</details></li>")
        else:
            out.append(f'<li class="quiet">{label}</li>')
    out.append("</ul>")
    return "".join(out)


def queue_html(queue: list[dict], day: date) -> str:
    caption = f"Fila na coleta de {data_br(day)} ({len(queue)} processos)"
    if not queue:
        return f'<p class="empty">{caption}: nenhum processo aguardando análise.</p>'
    rows = [
        f'<table class="queue" id="queue"><caption>{caption}</caption>'
        '<thead><tr><th>#</th><th>Processo</th><th>Assunto</th><th class="d">Entrada</th></tr>'
        "</thead><tbody>"
    ]
    for r in queue:
        rows.append(
            f'<tr><td>{r["posicao"]}</td><td class="p"><code>{html.escape(r["processo"] or "")}'
            f"</code></td><td>{html.escape(r['dsAssunto'] or '')}</td>"
            f'<td class="d">{r["entrada"] or "?"}</td></tr>'
        )
    rows.append("</tbody></table>")
    return "".join(rows)


def filter_box(target: str, items: str, placeholder: str) -> str:
    return (
        f'<input class="filter" type="search" data-target="{target}" data-items="{items}" '
        f'placeholder="{q(placeholder)}" aria-label="{q(placeholder)}"><p class="hint"></p>'
    )


def atom_feed(
    *,
    feed_id: str,
    title: str,
    self_url: str,
    alt_url: str,
    updated: str,
    entries: list[dict],
    xsl_href: str = "../feed.xsl",
    author: str = "anvisa-feeds (dados: ANVISA)",
) -> bytes:
    feed = ET.Element("feed", xmlns=ATOM)
    ET.SubElement(feed, "id").text = feed_id
    ET.SubElement(feed, "title").text = title
    ET.SubElement(feed, "updated").text = updated
    ET.SubElement(feed, "link", rel="self", href=self_url)
    ET.SubElement(feed, "link", rel="alternate", href=alt_url)
    ET.SubElement(feed, "generator", version=__version__).text = "anvisa-feeds"
    ET.SubElement(ET.SubElement(feed, "author"), "name").text = author
    for e in entries:
        entry = ET.SubElement(feed, "entry")
        ET.SubElement(entry, "id").text = e["id"]
        ET.SubElement(entry, "title").text = e["title"]
        ET.SubElement(entry, "updated").text = e["updated"]
        ET.SubElement(entry, "link", rel="alternate", href=e["link"])
        ET.SubElement(entry, "content", type="html").text = e["content"]
    # the stylesheet makes a browser show a readable page instead of raw XML; readers ignore it.
    # It lists entries as links only: rendering their HTML needs disable-output-escaping, which
    # Firefox does not support (it would print the tags as text).
    return (
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        + f'<?xml-stylesheet type="text/xsl" href="{xsl_href}"?>\n'.encode()
        + ET.tostring(feed, encoding="unicode").encode("utf-8")
    )


def fila_nav(root: str, *, cmed: bool) -> list[tuple[str, str]]:
    """The header links of the fila pages; the CMED one only once there are CMED pages."""
    links = [(f"{root}index.html", "Todas as filas"), (f"{root}ritmo.html", "Ritmo")]
    if cmed:
        links.append((f"{root}cmed/index.html", "Preços CMED"))
    links.append((f"{root}feeds.opml", "OPML"))
    return links


def page(
    title: str,
    body: str,
    *,
    stamp: str,
    url: str,
    description: str,
    root: str,
    feed_url: str | None = None,
    extra_head: str = "",
    heading: str | None = None,
    nav: list[tuple[str, str]] | None = None,
    provenance: str | None = None,
    relato_pagina: str | None = None,
) -> str:
    """The one HTML template. `url` is the canonical address; `feed_url` makes readers find the
    Atom feed from the page; `extra_head` is for JSON-LD; `root` is the relative path to the
    site root ('' on the index, '../' under fila/). `nav` replaces the header links (the fila
    ones by default) and `provenance` the footer's data sentence, for the CMED pages.
    `relato_pagina` replaces `url` in the footer's report link ('' on the 404, which is served at
    any missing path, so the reader fills the page in)."""
    head = [
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="color-scheme" content="light dark">',
        '<meta name="theme-color" content="#fff" media="(prefers-color-scheme: light)">',
        '<meta name="theme-color" content="#111214" media="(prefers-color-scheme: dark)">',
        f"<title>{q(title)}</title>",
        f'<meta name="description" content="{q(description)}">',
        f'<link rel="canonical" href="{q(url)}">',
    ]
    if feed_url:
        head.append(
            '<link rel="alternate" type="application/atom+xml" '
            f'title="{q(title)}" href="{q(feed_url)}">'
        )
    head += [
        '<meta property="og:type" content="website">',
        f'<meta property="og:title" content="{q(title)}">',
        f'<meta property="og:description" content="{q(description)}">',
        f'<meta property="og:url" content="{q(url)}">',
        '<meta property="og:locale" content="pt_BR">',
        f'<meta property="og:site_name" content="{q(SITE_NAME)}">',
        '<meta name="twitter:card" content="summary">',
        extra_head,
        f"<style>{CSS}</style></head><body>",
    ]
    if nav is None:
        nav = fila_nav(root, cmed=False)
    links = "".join(f'<a href="{q(href)}">{html.escape(text)}</a>' for href, text in nav)
    header = (
        f'<header class="site"><div class="wrap"><a class="name" href="{root}index.html">'
        f"{SITE_NAME}</a><nav>{links}"
        f'<a href="{REPO_URL}">GitHub</a></nav></div></header>'
    )
    if provenance is None:
        provenance = PROVENANCE
    footer = (
        f'<footer><div class="wrap"><p>{stamp}</p><p>{provenance}</p>'
        f"<p>{relato_rodape(url if relato_pagina is None else relato_pagina, title)}</p>"
        "</div></footer>"
    )
    return (
        "".join(head)
        + header
        + f'<main class="wrap">{heading or f"<h1>{html.escape(title)}</h1>"}{body}</main>'
        + footer
        + f"<script>{JS}</script></body></html>"
    )


def json_ld(obj: dict) -> str:
    """A JSON-LD script tag; `</` is escaped so no value can close the tag."""
    return (
        '<script type="application/ld+json">'
        + json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")
        + "</script>"
    )


def xml_bytes(root: ET.Element) -> bytes:
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    ).encode("utf-8")


def semanas_txt(r: ritmo.Ritmo) -> str:
    return " · ".join(str(n) for n in r.semanas)


def ritmo_linha(r: ritmo.Ritmo | None, *, root: str) -> str:
    """The one line about the ritmo on a subfila page, linking to the whole table."""
    if r is None:
        return ""
    return (
        f'<p class="ritmo-linha">Ritmo nas últimas {ritmo.WEEKS} semanas: {r.saidas} '
        f"saída{'' if r.saidas == 1 else 's'} "
        f"({semanas_txt(r)}, da mais antiga à mais recente), {ritmo.ROTULOS[r.situacao]}. "
        f'<a href="{root}ritmo.html#s{r.subfila}">Ritmo de todas as filas</a></p>'
    )


def ritmo_page(
    site: Path,
    ritmos: dict[int, ritmo.Ritmo],
    catalog: dict,
    janela: tuple[date, date],
    *,
    base_url: str,
    stamp: str,
    warn: str,
    nav: list[tuple[str, str]],
) -> None:
    """site/ritmo.html and site/ritmo.json: the exits of every subfila per week, área by área,
    with the rule behind each situação and no forecast date."""
    inicio, fim = janela
    contagem = {s: sum(1 for r in ritmos.values() if r.situacao == s) for s in ritmo.SITUACOES}
    com_saida = sum(1 for r in ritmos.values() if r.saidas)
    por_area: dict[str, list[tuple[str, str, ritmo.Ritmo]]] = {}
    for sub, r in ritmos.items():
        name, grupo, area = describe(catalog, sub)
        por_area.setdefault(area, []).append((grupo, name, r))
    secoes = []
    # describe() says ? for a subfila missing from the catalog: named here, and listed last
    for area in sorted(por_area, key=lambda a: (a == "?", a)):
        rotulo = "Fora do catálogo" if area == "?" else area
        linhas = []
        for grupo, name, r in sorted(por_area[area], key=lambda x: (x[0], x[1])):
            comeco = f"{round(100 * r.do_comeco / r.saidas)} %" if r.saidas else "—"
            linhas.append(
                f'<tr id="s{r.subfila}"><td><a href="fila/{r.subfila}.html">{html.escape(name)}</a>'
                f"<small>{html.escape(grupo)}</small></td>"
                f'<td class="n">{r.na_fila}</td><td class="p">{semanas_txt(r)}</td>'
                f'<td class="n">{r.saidas}</td><td class="n">{comeco}</td>'
                f"<td>{ritmo.ROTULOS[r.situacao]}</td></tr>"
            )
        secoes.append(
            f'<section data-group><h2 id="{slug(rotulo)}">{html.escape(rotulo)}</h2>'
            '<div class="scroll"><table class="queue ritmo"><thead><tr><th>Subfila</th>'
            '<th class="n">Na fila</th><th>Saídas por semana</th><th class="n">Total</th>'
            '<th class="n">Do começo</th><th>Situação</th></tr></thead><tbody>'
            + "".join(linhas)
            + "</tbody></table></div></section>"
        )
    resumo = ", ".join(ritmo.contar(contagem[s], s) for s in ritmo.SITUACOES)
    # the reason for no forecast is said only while the numbers on this page back it
    motivo = (
        " Por isso esta página não dá data prevista: na maioria das filas com saída, o número de "
        "saídas muda muito de uma semana para outra."
        if contagem["irregular"] > contagem["regular"]
        else " Esta página não dá data prevista."
    )
    periodo = f"{data_br(inicio)} a {data_br(fim)}"
    body = (
        warn + '<p class="lead">Quantos processos saíram de cada subfila por semana nas '
        f"{ritmo.WEEKS} semanas de {periodo}: {resumo}. Das {com_saida} subfilas com alguma "
        f"saída, {contagem['regular']} têm ritmo regular.{motivo}</p>"
        '<div class="box"><p>Saída é um processo que estava na fila num dia e não está no '
        "seguinte; a coleta não diz por quê. As semanas contam para trás a partir da coleta mais "
        "recente e vão da mais antiga à mais recente. “Do começo” é a parte das saídas que veio "
        f"das primeiras posições (até o número de saídas do dia, no mínimo {ritmo.HEAD_MIN}).</p>"
        f"<p><b>Regular</b>: {ritmo.REGULAR_MIN_EXITS} saídas ou mais e semanas parecidas entre "
        "si (o desvio fica abaixo da metade da média). <b>Irregular</b>: as outras com saída. "
        "<b>Parada</b>: com processos e nenhuma saída. <b>Vazia</b>: nenhum processo nas seis "
        f"semanas. <b>Dados incompletos</b>: menos de {ritmo.MIN_DAYS} dos {ritmo.DAYS} dias "
        "coletados.</p></div>"
        + filter_box("#ritmo", "tbody tr", "Filtrar por subfila ou grupo")
        + '<div id="ritmo">'
        + "".join(secoes)
        + "</div>"
    )
    description = (
        f"Ritmo das filas de análise da ANVISA: saídas por semana de {len(ritmos)} subfilas nas "
        f"{ritmo.WEEKS} semanas até {data_br(fim)}; "
        f"{ritmo.contar(contagem['regular'], 'regular')}, "
        f"{ritmo.contar(contagem['parada'], 'parada')}, sem data prevista."
    )
    (site / "ritmo.html").write_text(
        page(
            "Ritmo das filas",
            body,
            stamp=stamp,
            url=f"{base_url}/ritmo.html",
            description=description,
            root="",
            nav=nav,
            provenance=RITMO_PROVENANCE,
        ),
        encoding="utf-8",
    )
    itens = []
    for sub, r in sorted(ritmos.items()):
        name, grupo, area = describe(catalog, sub)
        itens.append(
            {
                "subfila": sub,
                "nome": name,
                "grupo": grupo,
                "area": area,
                "na_fila": r.na_fila,
                "semanas": list(r.semanas),
                "saidas": r.saidas,
                "do_comeco": r.do_comeco,
                "dias_com_dado": r.dias_com_dado,
                "situacao": r.situacao,
                "pagina": f"{base_url}/fila/{sub}.html",
            }
        )
    (site / "ritmo.json").write_text(
        json.dumps(
            {"de": inicio.isoformat(), "ate": fim.isoformat(), "subfilas": itens},
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )


def build_site(
    snapshots: Path,
    site: Path,
    *,
    base_url: str,
    base_tag: str,
    days: int = 30,
    notice: str | None = None,
    cmed_snapshots: Path | None = None,
    cmed_months: int = 12,
    situacao: Situacao | None = None,
    dcb: Dcb | None = None,
) -> dict:
    """Write site/index.html, site/feed.xsl, site/fila/<id>.xml and site/fila/<id>.html, and
    with CMED snapshots in `cmed_snapshots` (default `snapshots/cmed`) the site/cmed/ pages.
    `situacao` (situacao.carregar) and `dcb` (situacao.carregar_dcb) are passed on to the CMED
    data for the portal."""
    from .cmed_site import CMED_EXTENSO, build_cmed  # imports this module: resolved at call time

    all_days = snapshot_days(snapshots)
    window = all_days[-(days + 1) :]
    if not window:
        raise SystemExit("no snapshots to build from")
    catalog = load_catalog(snapshots)
    metas = {d: load_meta(snapshots, d) for d in window}
    base_url = base_url.rstrip("/")
    (site / "fila").mkdir(parents=True, exist_ok=True)
    (site / "feed.xsl").write_text(FEED_XSL, encoding="utf-8")

    # rolling pair of days: events per subfila per day with the day they are compared against
    # (the subfila's previous collection), oldest first; only the latest queues kept
    history: dict[int, list[tuple[date, date | None, list[dict]]]] = {}
    prev: dict[int, list[dict]] | None = None
    # the last day each subfila was actually collected, with its queue
    collected: dict[int, tuple[date, list[dict]]] = {}
    for day in window:
        curr = load_snapshot(snapshots, day)
        if prev is not None:
            for sub, events in diff_snapshots(prev, curr).items():
                # prev holds a subfila only once collected, so `collected` has its day
                history.setdefault(sub, []).append((day, collected[sub][0], events))
        collected.update({sub: (day, rows) for sub, rows in curr.items()})
        # a subfila the crawl failed on keeps its last queue, so the next day's diff still sees
        # what entered and left meanwhile; one dropped from the catalog is not carried
        failed = {f["subfila"] for f in metas[day].get("failed", [])}
        prev = {**{s: rows for s, rows in (prev or {}).items() if s in failed}, **curr}
    latest_day, latest = window[-1], curr  # the window is never empty (checked above)
    for sub in latest:
        history.setdefault(sub, [(latest_day, None, [])])  # seen only on the latest day

    meta = metas[latest_day]
    # a subfila the latest crawl failed on is not empty: it was not collected, and its pages say
    # so with the last queue that was, instead of "0 processos" today
    stale = {
        f["subfila"]: collected[f["subfila"]]
        for f in meta.get("failed", [])
        if f["subfila"] in collected and f["subfila"] not in latest
    }
    for sub, (day, _) in stale.items():  # keeps its page even with no diff to show
        history.setdefault(sub, [(day, None, [])])

    finished = datetime.fromisoformat(meta["finished"]).strftime("%d/%m/%Y %H:%M")
    stamp = (
        f"Última coleta bem-sucedida: {finished} (horário de Brasília), "
        f"{meta['subfilas_crawled']} de {meta['subfilas_total']} subfilas, {meta['rows']} processos"
        + (f", {len(meta['failed'])} subfilas falharam" if meta["failed"] else "")
        + "."
    )
    org = {"@type": "Organization", "name": "anvisa-feeds", "url": REPO_URL}
    # exits per week over the last six weeks, from every snapshot, not only the feed window
    ritmos = ritmo.medir(snapshots)
    # e.g. "today's crawl failed": shown on every page so a stale site says so, loudly
    warn = f'<div class="box warn">{html.escape(notice)}</div>' if notice else ""

    # the CMED pages, when there are CMED snapshots: their own index, feeds and OPML
    cmed_dir = Path(cmed_snapshots) if cmed_snapshots else Path(snapshots) / "cmed"
    cmed = build_cmed(
        cmed_dir,
        site,
        base_url=base_url,
        base_tag=base_tag,
        months=cmed_months,
        warn=warn,
        situacao=situacao,
        dcb=dcb,
    )

    for sub, days_events in history.items():
        name, grupo, area = describe(catalog, sub)
        title = f"{name} · {grupo} · {area}"
        newest_day = days_events[-1][0]
        # a subfila not collected today shows its last collected queue, with that day
        fresh = sub not in stale
        rows_day, rows = stale[sub] if not fresh else (latest_day, latest.get(sub, []))
        entries = []
        feed_url = f"{base_url}/fila/{sub}.xml"
        for day, base, events in reversed(days_events):
            # full queue only once, on the newest entry
            has_queue = sub in latest or not fresh
            queue = rows if day == newest_day and has_queue else None
            entries.append(
                {
                    "id": tag_uri(base_tag, "fila", str(sub), day.isoformat()),
                    "title": entry_title(day, base, events),
                    "updated": metas[day]["finished"],
                    "link": f"{base_url}/fila/{sub}.html",
                    "content": events_html(events, queue, rows_day, day=day, base=base),
                }
            )
        (site / "fila" / f"{sub}.xml").write_bytes(
            atom_feed(
                feed_id=tag_uri(base_tag, "fila", str(sub)),
                title=f"Fila ANVISA: {title}",
                self_url=f"{base_url}/fila/{sub}.xml",
                alt_url=f"{base_url}/fila/{sub}.html",
                updated=entries[0]["updated"],
                entries=entries,
            )
        )

        n = len(rows)
        count = (
            f"{n} processos em {data_br(latest_day)}"
            if fresh
            else f"não coletada em {data_br(latest_day)}; {n} processos na última coleta, "
            f"em {data_br(rows_day)}"
        )
        area_id, grupo_id = slug(area), f"{slug(area)}--{slug(grupo)}"  # grupo names repeat
        area_href, grupo_href = f"../index.html#{area_id}", f"../index.html#{grupo_id}"
        heading = (
            '<nav class="crumbs" aria-label="Você está em">'
            f'<a href="../index.html">Filas</a><span>›</span><a href="{area_href}">'
            f'{html.escape(area)}</a><span>›</span><a href="{grupo_href}">{html.escape(grupo)}</a>'
            f"</nav><h1>{html.escape(name)}</h1>"
            f'<p class="meta"><span>{count}</span>'
            f'<a class="pill" href="{sub}.xml" title="Cole este endereço no seu leitor de feeds">'
            f'Feed Atom</a><button class="pill copy" type="button" data-copy="{feed_url}" hidden>'
            "Copiar endereço do feed</button>"
            f'<a class="pill" href="{sub}.json" title="A fila de {data_br(rows_day)} em JSON">'
            "JSON</a></p>"
        )
        (site / "fila" / f"{sub}.json").write_text(
            json.dumps(
                {
                    "subfila": sub,
                    "nome": name,
                    "grupo": grupo,
                    "area": area,
                    "dia": latest_day.isoformat(),
                    "coleta": meta["finished"],
                    "pagina": f"{base_url}/fila/{sub}.html",
                    "feed": feed_url,
                    "mudancas": days_events[-1][2] if newest_day == latest_day else [],
                    # false when the latest crawl failed on this subfila: `fila` is then the
                    # queue of `fila_de`, the last day it was collected, not an empty queue
                    "coletada": fresh,
                    "fila_de": rows_day.isoformat(),
                    "fila": rows,
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        body = warn + ritmo_linha(ritmos.get(sub), root="../")
        body += f"<h2>Mudanças em {data_br(newest_day)}</h2>"
        events, queue_block = entries[0]["content"], ""
        if n >= FILTER_MIN_ROWS:
            # the filter sits right above the table, so split the entry content around it
            i = events.index('<table class="queue"')
            events, queue_block = events[:i], events[i:]
            queue_block = filter_box("#queue", "tbody tr", "Filtrar por processo ou assunto") + (
                queue_block
            )
        body += events + queue_block + history_html(days_events[:-1])
        body += relato(f"{base_url}/fila/{sub}.html", f"subfila {sub} ({name})")
        description = (
            f"Fila de análise da ANVISA, {name} ({grupo}, {area}): "
            f"{n} processos em {data_br(rows_day)}. "
            "Feed Atom com entradas, saídas e mudanças de posição entre uma coleta e a anterior."
        )
        crumbs = {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Filas", "item": f"{base_url}/"},
                {
                    "@type": "ListItem",
                    "position": 2,
                    "name": area,
                    "item": f"{base_url}/index.html#{area_id}",
                },
                {
                    "@type": "ListItem",
                    "position": 3,
                    "name": grupo,
                    "item": f"{base_url}/index.html#{grupo_id}",
                },
                {"@type": "ListItem", "position": 4, "name": name},
            ],
        }
        (site / "fila" / f"{sub}.html").write_text(
            page(
                title,
                body,
                stamp=stamp,
                url=f"{base_url}/fila/{sub}.html",
                description=description,
                root="../",
                feed_url=f"{base_url}/fila/{sub}.xml",
                extra_head=json_ld(crumbs),
                heading=heading,
                nav=fila_nav("../", cmed=bool(cmed)),
            ),
            encoding="utf-8",
        )

    ritmo_page(
        site,
        {s: ritmos[s] for s in history if s in ritmos},
        catalog,
        ritmo.janela(snapshots),
        base_url=base_url,
        stamp=stamp,
        warn=warn,
        nav=fila_nav("", cmed=bool(cmed)),
    )

    # sitemap: the HTML pages only (feeds are not pages); lastmod is the real fetch time
    urlset = ET.Element("urlset", xmlns=SITEMAP)
    pages = [(f"{base_url}/", meta["finished"]), (f"{base_url}/ritmo.html", meta["finished"])]
    pages += [(f"{base_url}/fila/{sub}.html", meta["finished"]) for sub in sorted(history)]
    pages += cmed["pages"] if cmed else []
    for loc, lastmod in pages:
        u = ET.SubElement(urlset, "url")
        ET.SubElement(u, "loc").text = loc
        ET.SubElement(u, "lastmod").text = lastmod
    (site / "sitemap.xml").write_bytes(xml_bytes(urlset))
    (site / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {base_url}/sitemap.xml\n", encoding="utf-8"
    )
    # 404.html: GitHub Pages serves it for any missing path, at any depth, so links are absolute
    (site / "404.html").write_text(
        page(
            "Página não encontrada",
            "<p>Este endereço não existe aqui. As filas estão na "
            f'<a href="{base_url}/index.html">página inicial</a>, uma por subfila; os preços de '
            f'medicamentos em <a href="{base_url}/cmed/index.html">Preços CMED</a>.</p>'
            "<p>Um feed que sumiu? As subfilas da ANVISA mudam de id às vezes: procure o nome na "
            "página inicial e assine de novo.</p>",
            stamp=stamp,
            url=f"{base_url}/404.html",
            description="Página não encontrada.",
            root=f"{base_url}/",
            extra_head='<meta name="robots" content="noindex">',
            nav=fila_nav(f"{base_url}/", cmed=bool(cmed)),
            relato_pagina="",
        ),
        encoding="utf-8",
    )

    # index: área → grupo → subfila
    by_area: dict[str, dict[str, list[tuple[str, int]]]] = {}
    for sub in history:
        name, grupo, area = describe(catalog, sub)
        by_area.setdefault(area, {}).setdefault(grupo, []).append((name, sub))
    index_description = (
        f"Filas de análise da ANVISA, coletadas da consulta pública: {len(history)} subfilas, "
        f"um feed Atom por subfila; última coleta em {data_br(latest_day)}."
    )
    lines = [
        warn,
        '<p class="lead">As <strong>filas de análise da ANVISA</strong>, as petições que aguardam '
        f"análise, coletadas da consulta pública, com um feed Atom por subfila. {len(history)} "
        f"filas; última coleta em {data_br(latest_day)}.</p>",
        '<div class="box"><strong>Como acompanhar seu processo.</strong> Encontre a subfila '
        "abaixo e abra a página: a fila inteira está lá, com um filtro por número de processo. "
        "Para receber as mudanças, copie o endereço do <em>feed</em> e cole no seu leitor "
        "(Feedly, Inoreader, NetNewsWire, Thunderbird…); muitos leitores filtram por texto, "
        "então filtre pelo número do processo. Para assinar todas as filas de uma vez, importe "
        'o <a href="feeds.opml">arquivo OPML</a>. Cada fila também existe em JSON '
        "(<code>fila/&lt;id&gt;.json</code>).</div>",
    ]
    if cmed:
        lines.append(
            '<p class="lead">Também aqui: os <a href="cmed/index.html">preços máximos de '
            f"medicamentos da {CMED_EXTENSO}</a>, a lista mensal em feeds por substância e por "
            f"laboratório; a mais recente é a lista no arquivo da ANVISA de "
            f"{cmed['publicado_em'][:10]}.</p>"
        )
    lines.append('<nav class="toc" aria-label="Áreas">')
    for area in sorted(by_area):
        count = sum(len(v) for v in by_area[area].values())
        lines.append(
            f'<a href="#{slug(area)}">{html.escape(area)}<span class="n">{count}</span></a>'
        )
    lines.append("</nav>")
    lines.append(filter_box("#filas", "ul.filas li", "Filtrar subfilas por nome"))
    lines.append('<div id="filas">')
    for area in sorted(by_area):
        lines.append(f'<section id="{slug(area)}" data-group><h2>{html.escape(area)}</h2>')
        for grupo in sorted(by_area[area]):
            lines.append(
                f'<div id="{slug(area)}--{slug(grupo)}" data-group><h3>{html.escape(grupo)}</h3>'
                '<ul class="filas">'
            )
            for name, sub in sorted(by_area[area][grupo]):
                n = len(stale[sub][1] if sub in stale else latest.get(sub, []))
                zero = " zero" if n == 0 or sub in stale else ""
                label = (
                    f"não coletada em {data_br(latest_day)}"
                    if sub in stale
                    else (f"{n} na fila" if n else "vazia")
                )
                lines.append(
                    f'<li><span class="t"><a href="fila/{sub}.html">{html.escape(name)}</a></span>'
                    f'<span class="n{zero}">{label}</span>'
                    f'<a class="feed" href="fila/{sub}.xml" title="Feed Atom desta subfila">'
                    "feed</a></li>"
                )
            lines.append("</ul></div>")
        lines.append("</section>")
    lines.append("</div>")
    lines += [
        '<section id="faq"><h2>Perguntas frequentes</h2>',
        "<h3>De quando são os dados?</h3>",
        f"<p>Da última coleta bem-sucedida, em {finished} (horário de Brasília), a data que o "
        "rodapé de cada página mostra. Uma subfila que não respondeu nessa coleta mostra a "
        "última fila coletada, com o dia dela. Uma coleta que falhou não gera mudança nenhuma: "
        "as páginas seguem com a anterior.</p>",
        "<h3>O que significam “entrou”, “saiu” e “mudou de posição”?</h3>",
        "<p>São a diferença entre uma coleta e a anterior para aquela subfila. Se a subfila não "
        "respondeu numa coleta, ou se a coleta de um dia falhou, a diferença cobre o período "
        "desde a última coleta dela. "
        "“Saiu da fila” quer dizer que o processo não aparece mais na fila de análise; "
        "o resultado da análise só está na consulta oficial.</p>",
        *(
            [
                "<h3>E os preços dos medicamentos?</h3>",
                '<p>A lista mensal da CMED está em <a href="cmed/index.html">Preços CMED</a>, '
                "com um feed por substância e por laboratório que diz o que entrou, saiu e "
                "mudou de preço a cada lista.</p>",
            ]
            if cmed
            else []
        ),
        "<h3>Isto é um serviço da ANVISA?</h3>",
        f'<p>Não. É um projeto independente e de <a href="{REPO_URL}">código aberto</a> que '
        "coleta as filas na consulta pública da ANVISA; o rodapé de cada página diz o que é "
        "calculado aqui.</p></section>",
    ]
    dataset = {
        "@context": "https://schema.org",
        "@type": "Dataset",
        "name": SITE_NAME,
        "description": index_description,
        "url": f"{base_url}/",
        "sameAs": REPO_URL,
        "isBasedOn": "https://consultas.anvisa.gov.br",
        "creator": org,
        "publisher": org,
        "inLanguage": "pt-BR",
        "keywords": ["ANVISA", "fila de análise", "petições", "regulatório", "Consultas Externas"],
        "spatialCoverage": {"@type": "Place", "name": "Brasil"},
        "temporalCoverage": f"{all_days[0].isoformat()}/..",  # first snapshot ever, not the window
        "dateModified": meta["finished"],
        "isAccessibleForFree": True,
        "distribution": [
            {
                "@type": "DataDownload",
                "encodingFormat": "text/x-opml",
                "contentUrl": f"{base_url}/feeds.opml",
            }
        ],
    }
    (site / "index.html").write_text(
        page(
            SITE_NAME,
            "".join(lines),
            stamp=stamp,
            url=f"{base_url}/",
            description=index_description,
            root="",
            extra_head=json_ld(dataset),
            nav=fila_nav("", cmed=bool(cmed)),
        ),
        encoding="utf-8",
    )

    # OPML: every feed, área → grupo → subfila, for readers that import a whole catalog
    opml = ET.Element("opml", version="2.0")
    ET.SubElement(ET.SubElement(opml, "head"), "title").text = SITE_NAME
    opml_body = ET.SubElement(opml, "body")
    for area in sorted(by_area):
        area_el = ET.SubElement(opml_body, "outline", text=area)
        for grupo in sorted(by_area[area]):
            grupo_el = ET.SubElement(area_el, "outline", text=grupo)
            for name, sub in sorted(by_area[area][grupo]):
                ET.SubElement(
                    grupo_el,
                    "outline",
                    text=f"{name} · {grupo}",
                    type="rss",
                    xmlUrl=f"{base_url}/fila/{sub}.xml",
                    htmlUrl=f"{base_url}/fila/{sub}.html",
                )
    (site / "feeds.opml").write_bytes(xml_bytes(opml))

    # meta.json: the latest crawl's meta plus catalog counts, for other sites (the hub) to read
    # without walking fila/<id>.json. Same keys as snapshots/<day>.meta.json, plus the totals.
    site_meta = {
        # the contract version for the hub, as in the anvisa-api manifest: raised only when a reader
        # must change to keep reading (a removed, renamed or redefined key), never for a new one
        "schema_version": META_SCHEMA_VERSION,
        **meta,
        "feeds": len(history),
        "first_snapshot": all_days[0].isoformat(),
        "catalog": {k: len(catalog[k]) for k in ("areas", "grupos", "subfilas")},
        "base_url": base_url,
        "generator": f"anvisa-feeds/{__version__}",
    }
    # the day's busiest subfilas, for the hub's "what moved today": entries and exits only
    movers = []
    for sub, days_events in history.items():
        day, base, events = days_events[-1]
        if day != latest_day:
            continue
        entered = sum(1 for e in events if e["type"] == "entered")
        left = sum(1 for e in events if e["type"] == "left")
        if entered or left:
            name, grupo, area = describe(catalog, sub)
            movers.append(
                {
                    "subfila": sub,
                    "nome": name,
                    "grupo": grupo,
                    "area": area,
                    "entraram": entered,
                    "sairam": left,
                    "fila": len(latest.get(sub, [])),
                    # this subfila's previous collection: earlier than novidades.base when the
                    # crawl failed on it then
                    "base": base.isoformat() if base else None,
                    "pagina": f"{base_url}/fila/{sub}.html",
                }
            )
    movers.sort(key=lambda m: (-(m["entraram"] + m["sairam"]), m["nome"]))
    site_meta["novidades"] = {
        "dia": latest_day.isoformat(),
        # the crawl the day's entries and exits are compared against: the previous snapshot,
        # more than a day back when a crawl was missed; absent with a single snapshot
        **({"base": window[-2].isoformat()} if len(window) > 1 else {}),
        "filas_com_movimento": len(movers),
        "entraram": sum(m["entraram"] for m in movers),
        "sairam": sum(m["sairam"] for m in movers),
        "filas": movers[:10],
    }
    if cmed:
        site_meta["cmed"] = {k: v for k, v in cmed.items() if k != "pages"}
    (site / "meta.json").write_text(
        json.dumps(site_meta, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    result = {"feeds": len(history), "days": len(window), "latest": latest_day.isoformat()}
    if cmed:
        result["cmed"] = {k: cmed[k] for k in ("stamp", "feeds", "months")}
    return result
