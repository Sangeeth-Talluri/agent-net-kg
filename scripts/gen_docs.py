#!/usr/bin/env python3
"""Generate docs/site/index.html from ontology.ttl.

A small, dependency-free stand-in for Widoco: every class and property
with its label, definition, superclasses, domain, and range, plus a
client-side search box. Regenerate after any ontology change and
publish with the gh-pages branch.

Run: python scripts/gen_docs.py
"""

import html
from pathlib import Path

import rdflib
from rdflib.namespace import OWL, RDF, RDFS

ROOT = Path(__file__).resolve().parents[1]
ONTOLOGY = ROOT / "ontology.ttl"
OUT = ROOT / "docs" / "site" / "index.html"
NET = rdflib.Namespace("https://example.org/ontology/network#")
DCT = rdflib.Namespace("http://purl.org/dc/terms/")


def local(uri) -> str:
    return str(uri).removeprefix(str(NET))


def term_names(g, subj, pred) -> list[str]:
    """Domain/range names, expanding anonymous owl:unionOf blank nodes
    into their member names. A blank node's rdflib id is a fresh hash
    on every parse, so rendering it would make the generated page
    non-deterministic (and the CI diff job would fail on every run)."""
    names = []
    for obj in g.objects(subj, pred):
        if isinstance(obj, rdflib.BNode):
            for union in g.objects(obj, OWL.unionOf):
                names.extend(
                    local(m)
                    for m in rdflib.collection.Collection(g, union))
        else:
            names.append(local(obj))
    return sorted(set(names))


def one(g, subj, pred):
    return next(g.objects(subj, pred), None)


def terms(g, rdf_type):
    out = []
    for subj in sorted(g.subjects(RDF.type, rdf_type), key=local):
        if not str(subj).startswith(str(NET)):
            continue
        out.append({
            "name": local(subj),
            "label": str(one(g, subj, RDFS.label) or local(subj)),
            "comment": str(one(g, subj, RDFS.comment) or ""),
            "super": sorted(local(s) for s in g.objects(subj, RDFS.subClassOf)
                            if str(s).startswith(str(NET))),
            "domain": term_names(g, subj, RDFS.domain),
            "range": term_names(g, subj, RDFS.range),
        })
    return out


def card(t, kind):
    sup = (f"<p class=meta>Subclass of: {', '.join(map(html.escape, t['super']))}</p>"
           if t["super"] else "")
    dom = (f"<p class=meta>Domain: {', '.join(map(html.escape, t['domain']))} · "
           f"Range: {', '.join(map(html.escape, t['range']))}</p>"
           if t["domain"] or t["range"] else "")
    comment = f"<p>{html.escape(t['comment'])}</p>" if t["comment"] else ""
    return (
        f"<article class=term data-name='{html.escape(t['name'].lower())}'>"
        f"<h3><code>net:{html.escape(t['name'])}</code> "
        f"<span class=kind>{kind}</span></h3>"
        f"<p class=label>{html.escape(t['label'])}</p>"
        f"{comment}"
        f"{sup}{dom}</article>"
    )


def main() -> None:
    g = rdflib.Graph()
    g.parse(ONTOLOGY, format="turtle")
    onto = next(g.subjects(RDF.type, OWL.Ontology))
    version = str(one(g, onto, OWL.versionInfo) or "")
    title = str(one(g, onto, DCT.title) or "agent-net-kg")
    desc = str(one(g, onto, DCT.description) or "")

    classes = terms(g, OWL.Class)
    obj_props = terms(g, OWL.ObjectProperty)
    data_props = terms(g, OWL.DatatypeProperty)

    # Group classes under their top-level ancestor for navigation.
    roots: dict[str, list] = {}
    for t in classes:
        roots.setdefault(t["super"][0] if t["super"] else "Top-level", []).append(t)

    sections = ""
    for root, members in sorted(roots.items()):
        cards = "\n".join(card(t, "class") for t in members)
        sections += (f"<section><h2>{html.escape(root)}</h2>\n{cards}\n</section>\n")

    obj_table = "\n".join(
        f"<tr><td><code>net:{html.escape(t['name'])}</code></td>"
        f"<td>{html.escape(t['label'])}</td>"
        f"<td>{html.escape(', '.join(t['domain']))}</td>"
        f"<td>{html.escape(', '.join(t['range']))}</td></tr>"
        for t in obj_props
    )
    data_table = "\n".join(
        f"<tr><td><code>net:{html.escape(t['name'])}</code></td>"
        f"<td>{html.escape(t['label'])}</td>"
        f"<td>{html.escape(', '.join(t['domain']))}</td>"
        f"<td>{html.escape(', '.join(t['range']))}</td></tr>"
        for t in data_props
    )

    page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} — {html.escape(version)}</title>
<style>
body{{font-family:system-ui,-apple-system,sans-serif;max-width:960px;margin:0 auto;
padding:2rem 1rem;color:#1f2328;background:#fff;line-height:1.5}}
h1{{font-size:1.8rem}} h2{{border-bottom:1px solid #d0d7de;padding-bottom:.3rem;margin-top:2rem}}
code{{background:#f6f8fa;padding:.1em .3em;border-radius:4px;font-size:.9em}}
.term{{border:1px solid #d0d7de;border-radius:8px;padding:1rem;margin:.75rem 0}}
.term h3{{margin:0 0 .3rem}} .label{{font-weight:600;margin:.2rem 0}}
.meta{{color:#656d76;font-size:.85rem;margin:.2rem 0}}
.kind{{color:#656d76;font-size:.75rem;font-weight:400}}
table{{border-collapse:collapse;width:100%}} td,th{{border:1px solid #d0d7de;
padding:.4rem .6rem;text-align:left;font-size:.9rem}} th{{background:#f6f8fa}}
#search{{width:100%;padding:.6rem;font-size:1rem;border:1px solid #d0d7de;border-radius:6px}}
a{{color:#0969da}}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p><strong>Version {html.escape(version)}</strong> · {len(g)} triples ·
<a href="https://github.com/Sangeeth-Talluri/agent-net-kg">GitHub</a> ·
<a href="demo.html">live demo</a> ·
<a href="sparql.html">SPARQL playground</a> ·
<a href="https://github.com/Sangeeth-Talluri/agent-net-kg/blob/main/ontology.ttl">ontology.ttl</a> ·
<a href="https://github.com/Sangeeth-Talluri/agent-net-kg/blob/main/docs/comparison.md">comparison</a></p>
<p>{html.escape(desc)}</p>
<input id="search" type="search" placeholder="Filter classes and properties…">
<script>
document.getElementById('search').addEventListener('input', e => {{
  const q = e.target.value.toLowerCase();
  document.querySelectorAll('.term, tr').forEach(el => {{
    el.style.display = el.textContent.toLowerCase().includes(q) ? '' : 'none';
  }});
}});
</script>
<h2>Classes ({len(classes)})</h2>
{sections}
<h2>Object properties ({len(obj_props)})</h2>
<table><tr><th>Property</th><th>Label</th><th>Domain</th><th>Range</th></tr>
{obj_table}</table>
<h2>Datatype properties ({len(data_props)})</h2>
<table><tr><th>Property</th><th>Label</th><th>Domain</th><th>Range</th></tr>
{data_table}</table>
<hr><p><small>Generated by <code>scripts/gen_docs.py</code> from
<code>ontology.ttl</code>. Namespace:
<code>https://example.org/ontology/network#</code> (a persistent
<code>w3id.org/agent-net-kg</code> namespace is being registered).</small></p>
</body></html>
"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page)
    print(f"wrote {OUT} ({len(classes)} classes, "
          f"{len(obj_props)} object, {len(data_props)} datatype properties)")


if __name__ == "__main__":
    main()
