"""The CMED side: monthly crawl (two conditional GETs), the keyed diff, and the cmed/ pages
built beside the fila ones. The fixtures are the 22-record samples of the anvisa-api repo."""

from __future__ import annotations

import csv
import io
import json
import lzma
import re
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import httpx
import pytest
from anvisa.dados import cmed as reader
from anvisa.dados.fetch import http_client
from typer.testing import CliRunner

from anvisa_feeds import cli, cmed, cmed_site
from anvisa_feeds.crawl import BRT
from anvisa_feeds.crawl import crawl as crawl_filas
from anvisa_feeds.diff import diff_keyed, summary_keyed
from anvisa_feeds.feeds import build_site

ATOM = "{http://www.w3.org/2005/Atom}"
FIXTURES = Path(__file__).parent / "fixtures" / "cmed"
ETAGS = {"pmc": '"105a8a6-65d6a342ad836"', "pmvg": '"10fc04a-65d6a358b7d85"'}
MODIFIED = {"pmc": "Fri, 09 Oct 2026 15:43:03 GMT", "pmvg": "Fri, 09 Oct 2026 15:43:26 GMT"}


class FakeDados:
    """Serves the two files with ETag and Last-Modified, honouring If-None-Match."""

    def __init__(self) -> None:
        self.files = {k: (FIXTURES / f).read_bytes() for k, f in reader.FILES.items()}
        self.etags = dict(ETAGS)
        self.modified = dict(MODIFIED)
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        kind = next((k for k, f in reader.FILES.items() if str(request.url).endswith(f)), None)
        if kind is None:
            return httpx.Response(404)
        headers = {"ETag": self.etags[kind], "Last-Modified": self.modified[kind]}
        if request.headers.get("If-None-Match") == self.etags[kind]:
            return httpx.Response(304, headers=headers)
        return httpx.Response(200, headers=headers, content=self.files[kind])

    def client(self) -> httpx.Client:
        return http_client(transport=httpx.MockTransport(self.handler))

    def next_month(self, edit) -> None:
        """A new cut: `edit(rows)` changes the parsed PMC rows in place (list of lists, header
        first); the PMVG file gets the same GGREM set with its own prices."""
        for kind in reader.KINDS:
            text = self.files[kind].decode("utf-8-sig")
            rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=";"))
            edit(kind, rows)
            buf = io.StringIO(newline="")
            csv.writer(buf, delimiter=";", lineterminator="\r\n").writerows(rows)
            self.files[kind] = ("﻿" + buf.getvalue()).encode("utf-8")
            self.etags[kind] = f'"{kind}-nov"'
            self.modified[kind] = "Mon, 09 Nov 2026 15:00:00 GMT"


@pytest.fixture
def dados() -> FakeDados:
    return FakeDados()


def snapshot_month(dados: FakeDados, out: Path, raw: Path) -> dict | None:
    with dados.client() as http:
        return cmed.crawl(out, raw_dir=raw, http=http, log=lambda s: None)


def test_crawl_writes_a_month_and_skips_when_unchanged(dados, tmp_path):
    out, raw = tmp_path / "cmed", tmp_path / "raw"
    meta = snapshot_month(dados, out, raw)
    assert meta and meta["stamp"] == "20261009" and meta["rows"] == 23
    assert meta["publicado_em"] == "09/10/2026 12:43:03"
    assert meta["only_pmc"] == 1 and meta["only_pmvg"] == 1
    assert [f["etag"] for f in meta["files"]] == [ETAGS["pmc"], ETAGS["pmvg"]]
    assert meta["release"] == "cmed-20261009"
    assert cmed.stamps(out) == ["20261009"] and cmed.load_meta(out, "20261009") == meta
    assert (raw / "TA_PRECO_MEDICAMENTO.csv").read_bytes() == dados.files["pmc"]
    rows = cmed.load_rows(out, "20261009")
    assert len(rows) == 23 and rows["538912020009303"]["pf_0"] == 3073
    assert rows["538912020009303"]["pmvg_0"] == 2465 and rows["538912020009303"]["cap"] == "N"
    with lzma.open(out / "20261009.jsonl.xz", "rt", encoding="utf-8") as fh:
        first = json.loads(next(fh))
    assert first == {"columns": list(reader.COLUMNS)}

    dados.requests.clear()
    assert snapshot_month(dados, out, raw) is None  # both 304
    sent = [r.headers.get("If-None-Match") for r in dados.requests]
    assert sent == [ETAGS["pmc"], ETAGS["pmvg"]]
    assert cmed.stamps(out) == ["20261009"]


def test_crawl_refetches_the_pair_when_one_file_changed(dados, tmp_path):
    out, raw = tmp_path / "cmed", tmp_path / "raw"
    snapshot_month(dados, out, raw)
    dados.etags["pmvg"], dados.modified["pmvg"] = '"x"', "Mon, 09 Nov 2026 15:00:00 GMT"
    dados.requests.clear()
    meta = snapshot_month(dados, out, raw)
    assert meta and meta["stamp"] == "20261009"  # the stamp is the PMC file's day
    urls = [str(r.url).rsplit("/", 1)[1] for r in dados.requests]
    assert urls == [reader.FILES["pmc"], reader.FILES["pmvg"], reader.FILES["pmc"]]


def test_crawl_refuses_a_month_that_lost_many_rows(dados, tmp_path):
    out, raw = tmp_path / "cmed", tmp_path / "raw"
    snapshot_month(dados, out, raw)

    def drop_three(kind, rows):
        del rows[1:4]  # 23 → 20 rows: under 95 % of the previous month

    dados.next_month(drop_three)
    with pytest.raises(SystemExit, match="20 rows against 23"):
        snapshot_month(dados, out, raw)
    assert cmed.stamps(out) == ["20261009"]  # nothing written
    with dados.client() as http:  # a list that really shrank goes in with a lower ratio
        meta = cmed.crawl(out, raw_dir=raw, http=http, log=lambda s: None, min_rows_ratio=0.5)
    assert meta and meta["stamp"] == "20261109" and meta["rows"] == 20


def test_the_comercializacao_year_rolling_over_is_not_a_change():
    a = {"g1": {"pf_0": 100, "comercializacao": "S", "comercializacao_periodo": "2025"}}
    b = {"g1": {"pf_0": 100, "comercializacao": "S", "comercializacao_periodo": "2026"}}
    assert diff_keyed(a, b, cmed_site.FIELDS) == []


def test_change_li_labels_fields_and_never_says_descontinuado():
    row = {"produto": "X", "apresentacao": "1 CP", "comercializacao_periodo": "2025"}
    li = cmed_site.change_li(
        {
            "type": "changed",
            "row": row,
            "changes": {"comercializacao": ["S", "N"], "regime_preco": ["Regulado", "Liberado"]},
        }
    )
    assert "sem comercialização informada em 2025" in li
    assert "regime de preço: Regulado → Liberado" in li
    assert "descontinu" not in li and "comercializacao" not in li


def test_diff_keyed_reports_entered_left_and_field_changes():
    a = {"g1": {"pf_0": 100, "tarja": "x"}, "g2": {"pf_0": 5, "tarja": "y"}, "g3": {"pf_0": 1}}
    b = {"g1": {"pf_0": 110, "tarja": "x"}, "g2": {"pf_0": 5, "tarja": "y"}, "g4": {"pf_0": 2}}
    events = diff_keyed(a, b, ("pf_0", "tarja"))
    assert [(e["type"], e["key"]) for e in events] == [
        ("changed", "g1"),
        ("left", "g3"),
        ("entered", "g4"),
    ]
    assert events[0]["changes"] == {"pf_0": [100, 110]} and events[0]["old"] == a["g1"]
    assert events[1]["row"] == a["g3"] and events[2]["old"] is None
    assert summary_keyed(events) == "1 entrou, 1 mudou, 1 saiu"
    assert summary_keyed([]) == "sem mudanças"
    # a field not listed does not count as a change
    assert diff_keyed(a, {**a, "g1": {"pf_0": 100, "tarja": "z"}}, ("pf_0",)) == []


def site_with_months(dados, client, tmp_path, months: int) -> tuple[Path, Path, dict]:
    """Fila snapshots for two days plus `months` CMED snapshots (the second month edits the
    PMC prices of two GGREMs, drops one and adds one), built into tmp_path/site."""
    snapshots, site = tmp_path / "snapshots", tmp_path / "site"
    crawl_filas(client, snapshots, day=date(2026, 9, 6), areas=[8], log=lambda s: None)
    out, raw = snapshots / "cmed", tmp_path / "raw"
    snapshot_month(dados, out, raw)
    if months > 1:

        def edit(kind, rows):
            h = rows[0]
            g, pf0, pmc0, tarja = (
                h.index("CÓDIGO GGREM"),
                h.index("PF 0%"),
                h.index("PMC 0 %") if "PMC 0 %" in h else None,
                h.index("TARJA"),
            )
            for r in rows[1:]:
                if r[g] == "538912020009303":  # BAYCUTEN: +10 % on PF 0 %, tarja changed
                    r[pf0] = "33,80"
                    r[tarja] = "Tarja Vermelha"
                if r[g] == "508011303163310" and pmc0 is not None:  # PROFLAM: PMC down
                    r[pmc0] = "40,00"
            rows[:] = [r for r in rows if r[g] != "526520120096607"]  # ZOLGENSMA leaves
            new = list(rows[1])
            new[g], new[h.index("SUBSTÂNCIA")] = "999999999999999", "NOVA SUBSTANCIA"
            new[h.index("PRODUTO")] = "NOVO"
            new[h.index("CNPJ")], new[h.index("LABORATÓRIO")] = "00.000.000/0001-91", "NOVO LAB"
            rows.append(new)

        dados.next_month(edit)
        snapshot_month(dados, out, raw)
    result = build_site(
        snapshots, site, base_url="https://x.test/f", base_tag="x.test,2026:f", cmed_months=12
    )
    return snapshots, site, result


def test_an_unchanged_run_records_the_check_and_keeps_the_download(
    dados, client, tmp_path, monkeypatch
):
    snapshots, site = tmp_path / "snapshots", tmp_path / "site"
    crawl_filas(client, snapshots, day=date(2026, 9, 6), areas=[8], log=lambda s: None)
    out, raw = snapshots / "cmed", tmp_path / "raw"
    baixado = datetime(2026, 10, 9, 15, 0, tzinfo=BRT)
    monkeypatch.setattr(cmed, "now", lambda: baixado)
    first = snapshot_month(dados, out, raw)
    assert first and first["fetched"] == first["verificado"] == baixado.isoformat()

    # a later run: both files answer 304; crawl-cmed prints the check and records it
    conferido = datetime(2026, 11, 25, 6, 2, tzinfo=BRT)
    monkeypatch.setattr(cmed, "now", lambda: conferido)
    monkeypatch.setattr(cli, "crawl_cmed", lambda *a, **k: cmed.crawl(*a, http=dados.client(), **k))
    res = CliRunner().invoke(
        cli.app, ["crawl-cmed", "--snapshots", str(out), "--raw-dir", str(raw)]
    )
    assert res.exit_code == 0, res.output
    printed = json.loads(res.stdout.strip().splitlines()[-1])
    assert printed == {"unchanged": True, "verificado": conferido.isoformat()}
    meta = cmed.load_meta(out, "20261009")
    assert meta["verificado"] == conferido.isoformat()
    assert meta == {**first, "verificado": conferido.isoformat()}  # fetched and the rest kept
    assert cmed.stamps(out) == ["20261009"]

    build_site(snapshots, site, base_url="https://x.test/f", base_tag="x.test,2026:f")
    index = (site / "cmed" / "index.html").read_text(encoding="utf-8")
    assert (
        "<p>Lista no arquivo da ANVISA de 09/10/2026 (23 apresentações): arquivo conferido em "
        "25/11/2026; baixado em 09/10/2026, quando mudou.</p>"
    ) in index
    site_meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))["cmed"]
    assert site_meta["verificado"] == conferido.isoformat()
    assert site_meta["fetched"] == baixado.isoformat()
    for nome in ("produtos.json", "todos.json"):
        dados_json = json.loads((site / "cmed" / "dados" / nome).read_text(encoding="utf-8"))
        assert dados_json["verificado"] == conferido.isoformat()
        assert dados_json["fetched"] == baixado.isoformat()


def test_a_meta_without_verificado_reads_as_checked_when_downloaded(dados, client, tmp_path):
    """Snapshots from before `verificado`: the download was their last check."""
    snapshots, site = tmp_path / "snapshots", tmp_path / "site"
    crawl_filas(client, snapshots, day=date(2026, 9, 6), areas=[8], log=lambda s: None)
    meta = snapshot_month(dados, snapshots / "cmed", tmp_path / "raw")
    assert meta
    del meta["verificado"]
    (snapshots / "cmed" / "20261009.meta.json").write_text(json.dumps(meta), encoding="utf-8")
    build_site(snapshots, site, base_url="https://x.test/f", base_tag="x.test,2026:f")
    assert (
        json.loads((site / "meta.json").read_text(encoding="utf-8"))["cmed"]["verificado"]
        == meta["fetched"]
    )


def test_build_without_cmed_snapshots_is_the_fila_site(client, tmp_path):
    snapshots, site = tmp_path / "snapshots", tmp_path / "site"
    crawl_filas(client, snapshots, day=date(2026, 9, 6), areas=[8], log=lambda s: None)
    result = build_site(snapshots, site, base_url="https://x.test/f", base_tag="x.test,2026:f")
    assert "cmed" not in result and not (site / "cmed").exists()
    meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))
    assert "cmed" not in meta
    assert "cmed/index.html" not in (site / "index.html").read_text(encoding="utf-8")


def test_first_month_builds_feeds_without_a_diff(dados, client, tmp_path):
    _, site, result = site_with_months(dados, client, tmp_path, 1)
    assert result["cmed"] == {"stamp": "20261009", "feeds": 1 + 20 + 16, "months": 1}
    cmed_dir = site / "cmed"
    for f in ("index.html", "geral.xml", "cmed.opml", "feed.xsl"):
        assert (cmed_dir / f).exists()
    subst = ET.parse(cmed_dir / "substancia" / "acebrofilina.xml").getroot()
    assert subst.find(f"{ATOM}id").text == "tag:x.test,2026:f:cmed/substancia/acebrofilina"
    entries = subst.findall(f"{ATOM}entry")
    assert len(entries) == 1
    # the first list has nothing to compare with: not "sem mudanças"
    assert entries[0].find(f"{ATOM}title").text == (
        "Lista no arquivo da ANVISA de 09/10/2026: a primeira lista guardada aqui, sem comparação"
    )
    assert entries[0].find(f"{ATOM}id").text.endswith("/acebrofilina/20261009")
    content = entries[0].find(f"{ATOM}content").text
    assert (
        "Lista no arquivo da ANVISA de 09/10/2026 (2 apresentações)" in content
        and "ACEBROFILINA" in content
    )
    raw = (cmed_dir / "substancia" / "acebrofilina.xml").read_bytes()
    assert b'href="../feed.xsl"' in raw and b"dados: CMED/ANVISA" in raw
    assert b'href="feed.xsl"' in (cmed_dir / "geral.xml").read_bytes()
    lab = ET.parse(cmed_dir / "laboratorio" / "18459628000115.xml").getroot()
    assert lab.find(f"{ATOM}title").text == "Preços CMED: BAYER S.A."
    page = (cmed_dir / "substancia" / "acebrofilina.html").read_text(encoding="utf-8")
    head = page.split("<body>")[0]
    assert (
        '<link rel="canonical" href="https://x.test/f/cmed/substancia/acebrofilina.html">' in head
    )
    assert 'href="https://x.test/f/cmed/substancia/acebrofilina.xml">' in head
    assert "Preços CMED</a>" in page and "Todas as filas</a>" in page
    assert "dados.anvisa.gov.br" in page and "API Consultas Externas" not in page
    data = json.loads((cmed_dir / "substancia" / "acebrofilina.json").read_text(encoding="utf-8"))
    assert data["substancia"] == "ACEBROFILINA" and data["lista"] == "20261009"
    assert list(data["apresentacoes"][0]) == list(cmed_site.JSON_FIELDS)
    assert data["mudancas"] == []
    index = (cmed_dir / "index.html").read_text(encoding="utf-8")
    assert "a primeira lista guardada" in index and "releases/tag/cmed-20261009" in index
    assert "sem mudanças" not in index and "sem mudanças" not in page
    assert "<h2>Mudanças</h2><p>a primeira lista guardada aqui, sem comparação</p>" in page
    # the footer dates the list by the ANVISA file and says when it was checked and downloaded
    assert "<p>Lista no arquivo da ANVISA de 09/10/2026 (23 apresentações): arquivo " in index
    assert "Última lista" not in index and "a cada mês" not in index
    start = index.index('<script type="application/ld+json">') + len(
        '<script type="application/ld+json">'
    )
    ld = json.loads(index[start : index.index("</script>", start)])
    assert ld["@type"] == "Dataset"
    assert "license" not in ld  # the code's MIT licence is not the data's
    assert index.count('<a class="feed"') == 20 + 16
    opml = ET.parse(cmed_dir / "cmed.opml").getroot()
    assert len(opml.findall(".//outline[@type='rss']")) == 1 + 20 + 16
    sm = ET.parse(site / "sitemap.xml").getroot()
    locs = [u[0].text for u in sm]
    assert "https://x.test/f/cmed/" in locs and locs.count("https://x.test/f/") == 1
    assert sum(1 for loc in locs if "/cmed/" in loc) == 1 + 20 + 16
    meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))
    assert meta["cmed"]["rows"] == 23 and meta["cmed"]["substancias"] == 20
    assert meta["cmed"]["laboratorios"] == 16 and meta["cmed"]["feeds"] == 1 + 20 + 16
    assert meta["cmed"]["events"] == {"entered": 0, "changed": 0, "left": 0}
    assert meta["feeds"] == result["feeds"]  # the fila count is untouched
    home = (site / "index.html").read_text(encoding="utf-8")
    assert 'href="cmed/index.html"' in home


def test_second_month_diffs_and_groups(dados, client, tmp_path):
    snapshots, site, result = site_with_months(dados, client, tmp_path, 2)
    assert cmed.stamps(snapshots / "cmed") == ["20261009", "20261109"]
    assert result["cmed"]["months"] == 2 and result["cmed"]["stamp"] == "20261109"
    cmed_dir = site / "cmed"
    meta = json.loads((site / "meta.json").read_text(encoding="utf-8"))["cmed"]
    assert meta["events"] == {"entered": 1, "changed": 2, "left": 1}
    bayer = ET.parse(cmed_dir / "laboratorio" / "18459628000115.xml").getroot()
    entries = bayer.findall(f"{ATOM}entry")
    # like the filas: the first list has no diff, so the feed carries one entry per later list
    assert [e.find(f"{ATOM}title").text for e in entries] == [
        "Lista no arquivo da ANVISA de 09/11/2026: 1 mudou"
    ]
    content = entries[0].find(f"{ATOM}content").text
    assert "BAYCUTEN N" in content and "R$ 30,73 → R$ 33,80 +10,0 %" in content
    assert "tarja: - (*) → Tarja Vermelha" in content
    assert "Lista no arquivo da ANVISA de 09/11/2026 (3 apresentações)" in content
    page = (cmed_dir / "laboratorio" / "18459628000115.html").read_text(encoding="utf-8")
    assert "Listas anteriores" not in page  # nothing before the first diff
    # the heading says what the diff compares; the count is dated by the same file
    assert (
        "<h2>Lista no arquivo da ANVISA de 09/11/2026 contra a de 09/10/2026</h2>" in page
        and "Lista no arquivo da ANVISA de 09/11/2026: 3 apresentações</span>" in page
    )
    general = ET.parse(cmed_dir / "geral.xml").getroot()
    newest = general.findall(f"{ATOM}entry")[0]
    assert newest.find(f"{ATOM}title").text == (
        "Lista no arquivo da ANVISA de 09/11/2026: 1 entrou, 2 mudaram, 1 saiu"
    )
    assert "ZOLGENSMA" in newest.find(f"{ATOM}content").text
    d = meta["destaques"]
    assert d["altas"][0]["produto"] == "BAYCUTEN N" and d["altas"][0]["variacao"] == 10.0
    assert d["altas"][0]["pf_de"] == 3073 and d["altas"][0]["pf_para"] == 3380
    assert d["altas"][0]["pagina"].endswith(
        "/cmed/substancia/21-acetato-de-dexametasona-clotrimazol.html"
    )
    assert [x["produto"] for x in d["entradas"]] == ["NOVO"]
    assert [x["produto"] for x in d["saidas"]] == ["ZOLGENSMA"] and d["saidas"][0][
        "pf_para"
    ] is None
    index = (cmed_dir / "index.html").read_text(encoding="utf-8")
    assert "Maiores altas de PF" in index and "BAYCUTEN N" in index
    comparado = "lista no arquivo da ANVISA de 09/11/2026 contra a de 09/10/2026"
    assert f"<h2>Maiores altas de PF: {comparado}</h2>" in index
    assert f"<h2>Entradas e saídas: {comparado}</h2>" in index
    assert "(PF novo − PF anterior) ÷ PF anterior" in index  # the ranking says how
    assert "Lista no arquivo da ANVISA de 09/11/2026 contra a de 09/10/2026: 1 entrou" in index
    assert "NOVO" in index and "ZOLGENSMA" in index
    # the new substância has a page and the one that left keeps a page saying so
    assert (cmed_dir / "substancia" / "nova-substancia.html").exists()
    page = (cmed_dir / "substancia" / "onasemnogeno-abeparvoveque.html").read_text(encoding="utf-8")
    assert "saiu da lista" in page
    # its empty group is its own sentence, not a caption with "(0 apresentações)"
    assert (
        "Lista no arquivo da ANVISA de 09/11/2026: nenhuma apresentação desta substância." in page
    )
    assert "(0 apresentações)" not in page
    data = json.loads(
        (cmed_dir / "substancia" / "nova-substancia.json").read_text(encoding="utf-8")
    )
    assert data["mudancas"][0]["type"] == "entered" and "old" not in data["mudancas"][0]


def test_pages_fit_a_phone_and_the_feeds_keep_their_content(dados, client, tmp_path):
    _, site, _ = site_with_months(dados, client, tmp_path, 2)
    cmed_dir = site / "cmed"
    slug = "21-acetato-de-dexametasona-clotrimazol"
    index = (cmed_dir / "index.html").read_text(encoding="utf-8")
    # an association is one word without spaces: the page lets it break after each ";"
    assert "DEXAMETASONA;<wbr>CLOTRIMAZOL" in index
    page = (cmed_dir / "substancia" / f"{slug}.html").read_text(encoding="utf-8")
    assert "<h1>21-ACETATO DE DEXAMETASONA;<wbr>CLOTRIMAZOL</h1>" in page
    # every table scrolls inside its own box and is marked cmed; the index highlights too
    tables = page.count("<table")
    assert tables and page.count(cmed_site.PAGE_TABLE) == tables
    assert page.count("</table></div>") == tables
    assert cmed_site.PAGE_TABLE in index
    # in a table cell too (the laboratório page lists the substância), never in an attribute
    lab = (cmed_dir / "laboratorio" / "18459628000115.html").read_text(encoding="utf-8")
    assert "<td>21-ACETATO DE DEXAMETASONA;<wbr>CLOTRIMAZOL</td>" in lab
    assert not re.search(r'="[^"]*<wbr>', lab)
    # the feeds of the same pages are untouched
    for feed_path in (
        cmed_dir / "substancia" / f"{slug}.xml",
        cmed_dir / "laboratorio" / "18459628000115.xml",
    ):
        feed = feed_path.read_text(encoding="utf-8")
        assert "scroll" not in feed and "wbr" not in feed and 'class="queue"' in feed


def test_prices_are_spelled_out_and_the_yearly_adjustment_cites_the_law(dados, client, tmp_path):
    _, site, _ = site_with_months(dados, client, tmp_path, 2)
    index = (site / "cmed" / "index.html").read_text(encoding="utf-8")
    lab = (site / "cmed" / "laboratorio" / "18459628000115.html").read_text(encoding="utf-8")
    filas = (site / "index.html").read_text(encoding="utf-8").split("<main")[1].split("</h1>")[1]
    extenso = cmed_site.CMED_EXTENSO
    # the fila index's lead spells CMED out too
    assert filas.index("CMED") == filas.index(extenso) + len(extenso) - len("CMED)")
    for page in (index, lab):
        main = page.split("<main")[1]
        # each page spells PF, PMC and PMVG out before it first uses them, and only once
        first = re.search(r"\b(PF|PMC|PMVG)\b", main).start()
        assert main.index(cmed_site.SIGLAS) == first
        assert main.count("preço fábrica") == 1
        # CMED and ICMS too: spelled out once, where the text first uses them (the h1 and the
        # crumbs before it are names, not text)
        text = main.split("</h1>", 1)[1]
        assert text.count(extenso) == 1
        assert text.index("CMED") == text.index(extenso) + len(extenso) - len("CMED)")
        assert text.count("Imposto sobre Circulação de Mercadorias e Serviços") == 1
        assert text.index("ICMS") == text.index("ICMS (Imposto sobre Circulação")
    # "preços máximos" once in the index's text (the lead), not again in the FAQ or the footer
    assert index.split("<main")[1].split("</main>")[0].lower().count("preços máximos") == 1
    assert "preços máximos" not in index.split("<footer")[1].lower()
    # the yearly adjustment: the law, linked, with the day it was checked; no month promised
    lei = cmed_site.AJUSTE_ANUAL
    assert (
        f'<a href="{lei["url"]}">Lei 10.742/2003, art. 4º, § 7º</a>, conferida em 25/11/2026'
        in (index)
    )
    assert lei["url"].startswith("https://www.planalto.gov.br/")
    assert "março ou abril" not in index and "reajusta" not in index


def test_long_substancia_names_get_short_stable_slugs():
    name = "A" * 300
    slugs = cmed_site.unique_slugs([name, "B"])
    assert len(slugs[name]) <= cmed_site.SLUG_MAX and slugs["B"] == "b"
    assert slugs == cmed_site.unique_slugs(["B", name])  # order of input does not matter
    both = cmed_site.unique_slugs(["Ácido X", "Acido X"])
    assert sorted(both.values()) == ["acido-x", "acido-x-2"]
