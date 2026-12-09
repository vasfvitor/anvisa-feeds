"""CMED data for the public portal: one JSON per product (registro_produto) with the maximum
consumer price (PMC) of each presentation at every ICMS rate, the same products in one file
(todos.json, so the portal build makes one request instead of thousands), a search index and the
schema.

Only presentations sold in pharmacies (with some PMC) go in; hospital-only ones have no PMC, except
a few that the list marks hospital-only and still prices, which go in flagged. The one row with no
registro (`-` in the list) has no product to go under and stays out. Prices stay as the list gives
them, in centavos. Written under site/cmed/dados/ by build_cmed.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

from anvisa.dados import cmed as reader

from .situacao import Dcb, Situacao

SCHEMA = Path(__file__).with_name("cmed_dados_schema.md")
# "17,5" in the list → "17.5" in the JSON keys; column suffix "17_5"
ALIQUOTAS = [(a.replace(",", "."), a.replace(",", "_")) for a in reader.ALIQUOTAS]


def _mais_comum(values: list[str | None]) -> str | None:
    found = Counter(v for v in values if v)
    return found.most_common(1)[0][0] if found else None


def _precos(row: dict, *, alc: bool) -> dict[str, int]:
    out = {}
    for chave, sufixo in ALIQUOTAS:
        if alc and chave == "0":
            continue  # 0% has no ALC variant
        valor = row.get(f"pmc_{sufixo}_alc" if alc else f"pmc_{sufixo}")
        if valor is not None:
            out[chave] = valor
    return out


def apresentacao(row: dict) -> dict:
    return {
        "ggrem": row["ggrem"],
        "apresentacao": row["apresentacao"],
        "eans": [row[k] for k in ("ean_1", "ean_2", "ean_3") if row.get(k)],
        "regime_preco": row["regime_preco"],
        "comercializado": row["comercializacao"] == "S",
        "comercializacao_periodo": row["comercializacao_periodo"],
        "restricao_hospitalar": row["restricao_hospitalar"] == "S",
        "icms_0": row["icms_0"] == "S",
        "pmc": _precos(row, alc=False),
        "pmc_alc": _precos(row, alc=True),
    }


def produtos(
    rows: dict[str, dict],
    *,
    stamp: str,
    publicado_em: str,
    feeds: dict[str, str] | None = None,
    situacao: dict[str, dict] | None = None,
) -> list[dict]:
    """Group presentations with a PMC by registro_produto, sorted by it. `feeds` maps a
    substância to its feed URL: the slug depends on names the portal never sees (hospital-only
    rows, event history) and on a hash for long names, so the portal reads it instead of
    rebuilding it. `situacao` (situacao.carregar) adds the registration status and the ANVISA
    measures by registro; without it (source unavailable) both keys are left out."""
    feeds = feeds or {}
    grupos: dict[str, list[dict]] = defaultdict(list)
    for row in rows.values():
        if row.get("registro_produto") and _precos(row, alc=False):
            grupos[row["registro_produto"]].append(row)
    out = []
    for registro, lista in sorted(grupos.items()):
        lista.sort(key=lambda r: (r["apresentacao"] or "", r["ggrem"]))
        substancia = _mais_comum([r["substancia"] for r in lista])
        extra = {}
        if situacao is not None:
            s = situacao.get(registro)
            extra = {
                "situacao": {"ativo": s["ativo"], "vencimento": s["vencimento"]} if s else None,
                "medidas": s["medidas"] if s else [],
            }
        out.append(
            {
                "registro_produto": registro,
                "produto": _mais_comum([r["produto"] for r in lista]),
                "laboratorio": _mais_comum([r["laboratorio"] for r in lista]),
                "cnpj": _mais_comum([r["cnpj"] for r in lista]),
                "substancia": substancia,
                "feed_substancia": feeds.get(substancia) if substancia else None,
                "classe_terapeutica": _mais_comum([r["classe_terapeutica"] for r in lista]),
                "tipo_produto": _mais_comum([r["tipo_produto"] for r in lista]),
                "tarja": _mais_comum([r["tarja"] for r in lista]),
                "stamp": stamp,
                "publicado_em": publicado_em,
                "apresentacoes": [apresentacao(r) for r in lista],
                **extra,
            }
        )
    return out


def indice(lista: list[dict], *, stamp: str, publicado_em: str) -> dict:
    return {
        "stamp": stamp,
        "publicado_em": publicado_em,
        "produtos": [
            {
                "registro_produto": p["registro_produto"],
                "produto": p["produto"],
                "laboratorio": p["laboratorio"],
                "substancia": p["substancia"],
                "tipo_produto": p["tipo_produto"],
                "apresentacoes": len(p["apresentacoes"]),
                "comercializado": any(a["comercializado"] for a in p["apresentacoes"]),
            }
            for p in lista
        ],
    }


def _compact(obj: object) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n"


# The contract version of produtos.json, todos.json and substancias.json, as in the anvisa-api
# manifest: a new field keeps it, a field removed, renamed or with another meaning raises it
# (cmed_dados_schema.md, "Versão do contrato"); the portal refuses a version it does not know
SCHEMA_VERSION = 1


def write_dados(
    out: Path,
    rows: dict[str, dict],
    *,
    stamp: str,
    publicado_em: str,
    fetched: str | None = None,
    verificado: str | None = None,
    feeds: dict[str, str] | None = None,
    situacao: Situacao | None = None,
    dcb: Dcb | None = None,
) -> int:
    """Write out/dados/{produtos.json, todos.json, substancias.json, schema.md,
    produto/<registro_produto>.json}; returns the number of products. Both index files carry
    `situacao_fonte`: the anvisa-api build the registration data came from, or null when it
    could not be read, and the times of the download (`fetched`) and of the last check of the
    ANVISA files (`verificado`).
    `substancias.json` has the official names of this list's substâncias, apart because they
    are under another license; `fonte` is null when they could not be read."""
    registros = situacao.registros if situacao else None
    lista = produtos(rows, stamp=stamp, publicado_em=publicado_em, feeds=feeds, situacao=registros)
    fonte = situacao.fonte if situacao else None
    pasta = Path(out) / "dados" / "produto"
    pasta.mkdir(parents=True, exist_ok=True)
    for p in lista:
        (pasta / f"{p['registro_produto']}.json").write_text(_compact(p), encoding="utf-8")
    idx = indice(lista, stamp=stamp, publicado_em=publicado_em)
    quando = {"fetched": fetched, "verificado": verificado}
    (pasta.parent / "produtos.json").write_text(
        _compact({"schema_version": SCHEMA_VERSION, **idx, **quando, "situacao_fonte": fonte}),
        encoding="utf-8",
    )
    todos = {
        "schema_version": SCHEMA_VERSION,
        "stamp": stamp,
        "publicado_em": publicado_em,
        **quando,
        "situacao_fonte": fonte,
        "produtos": lista,
    }
    (pasta.parent / "todos.json").write_text(_compact(todos), encoding="utf-8")
    nomes = dcb.nomes if dcb else {}
    desta_lista = sorted({p["substancia"] for p in lista} & nomes.keys())
    substancias = {
        "schema_version": SCHEMA_VERSION,
        "fonte": dcb.fonte if dcb else None,
        "substancias": {s: nomes[s] for s in desta_lista},
    }
    (pasta.parent / "substancias.json").write_text(_compact(substancias), encoding="utf-8")
    (pasta.parent / "schema.md").write_text(SCHEMA.read_text(encoding="utf-8"), encoding="utf-8")
    return len(lista)
