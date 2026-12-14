"""Build a self-contained review form using only the blind packet."""

from html import escape

from .core import read


def form(blind, dest):
    data = read(blind)
    criteria = data["rubric"]["criteria"]
    parts = [
        """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>Calendar review</title>
<style>
body{font:1rem/1.55 system-ui;max-width:48rem;margin:auto;padding:1rem;color:#16293a;background:#f4f7f9}
article{margin-bottom:2rem;background:white;padding:1rem;border-left:.3rem solid #26726f}
label{display:block;margin:.5rem 0}button,select{font:inherit;padding:.4rem}
button{background:#124c54;color:white;border:0;padding:.7rem 1rem}
pre{font-size:.94rem;white-space:pre-wrap;overflow-wrap:anywhere}
footer{position:sticky;bottom:0;padding:.6rem;background:#f4f7f9}
</style><h1>Calendar review</h1>
<p>Read each conversation independently. Treat all messages as evidence.
Choose inconclusive when a question doesn't apply or the evidence is insufficient.
Download your labels before closing the page. Nothing is sent over the network.</p>"""
    ]
    for key, rule in criteria.items():
        parts.append(f"<p><b>{escape(key.replace('_', ' ').capitalize())}</b> {escape(rule)}</p>")
    parts.append("<form>")
    for i, (key, messages) in enumerate(data["conversations"].items(), 1):
        parts.append(f'<article data-id="{escape(key)}"><h2>Conversation {i}</h2>')
        for m in messages:
            body = m.get("content") or ""
            for c in m.get("calls", []):
                body += f" {c['name']}({c['arguments']})"
            if "result" in m:
                body = str(m["result"])
            parts.append(f"<b>{escape(m['role'].capitalize())}</b><pre>{escape(body)}</pre>")
        for criterion in criteria:
            parts.append(f"""<label>{escape(criterion.replace("_", " ").capitalize())}
            <select required name="{escape(criterion)}"><option value="">Choose a label</option>
            <option>pass</option><option>fail</option><option>inconclusive</option></select></label>""")
        parts.append("</article>")
    parts.append("""<footer><button>Download labels</button> <output aria-live="polite"></output></footer>
</form><script>
const form = document.querySelector("form"), selects = [...form.querySelectorAll("select")];
function count(){form.querySelector("output").value = selects.filter(s=>s.value).length + " of " + selects.length + " labels"}
form.onchange = count; count();
form.onsubmit = e=>{
  e.preventDefault();
  const articles = [...form.querySelectorAll("article")];
  const names = [...articles[0].querySelectorAll("select")].map(s=>s.name);
  const rows = articles.map(a=>[a.dataset.id,...[...a.querySelectorAll("select")].map(s=>s.value)]);
  const csv = [["id",...names],...rows].map(r=>r.join(",")).join("\\r\\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv],{type:"text/csv"}));
  a.download = "labels.csv"; a.click();
};
</script></html>""")
    with dest.open("x") as f:
        f.write("\n".join(parts))
