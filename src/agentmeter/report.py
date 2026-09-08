"""Self-contained HTML report -- "Flight Recorder".

A complete rebuild, not a theme over the old markup. The previous version was
seven stacked tables of equal weight, which made the reader do the ranking. This
one is a five-act read with a different job per act:

  01 VERDICT   one number, one sentence, four instruments
  02 BURN      the signature visual: your usage as a ribbon, refusals marked
  03 LEDGER    dense Bloomberg-style breakdown, monospace numerics
  04 REFUSALS  every rate limit as a timeline strip
  05 COVERAGE  what this does and does not measure

Motion comes from CSS scroll-driven animations (`animation-timeline: view()`),
which run on the compositor rather than the main thread and need no library.
Everything is visible without them, so an older browser degrades to a static
page rather than a blank one. A few lines of inline JS handle the count-up and
decode effects that CSS cannot express. `prefers-reduced-motion` disables all
of it.

Still one file, still no network: no CDN, no fonts, no external anything.
"""

from __future__ import annotations

import datetime as _dt
import html
from typing import List, Optional

from . import analyse, pricing, usage
from .render import human_tokens, money

# --------------------------------------------------------------------------
# style

_CSS = """
@property --fill { syntax: '<number>'; initial-value: 0; inherits: false; }

:root {
  color-scheme: dark light;
  --bg:#0d0c0b; --bg2:#131211; --panel:#171614; --line:#2a2724; --line2:#3a3531;
  --ink:#f2ede6; --dim:#9a9088; --faint:#635c55;
  --ember:#ff8a3d; --ember-dim:#b35a24; --signal:#4ddb9a; --alert:#ff5c4d;
  --gold:#e8b34a;
  --grid: rgba(255,255,255,.035);
  --mono: ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace;
  --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif;
  --r:10px;
}
@media (prefers-color-scheme: light) {
  :root {
    --bg:#f7f4ef; --bg2:#f1ece4; --panel:#fffdfa; --line:#e2dad0; --line2:#d0c6ba;
    --ink:#1a1714; --dim:#6d635a; --faint:#a1968b;
    --ember:#c2521a; --ember-dim:#e08a5f; --signal:#1f7a55; --alert:#bc3226;
    --gold:#9a6f14;
    --grid: rgba(0,0,0,.045);
  }
}
* { box-sizing:border-box; }
html { scroll-behavior:smooth; }
body {
  margin:0; background:var(--bg); color:var(--ink);
  font:16px/1.6 var(--sans); -webkit-font-smoothing:antialiased;
  background-image:
    linear-gradient(var(--grid) 1px, transparent 1px),
    linear-gradient(90deg, var(--grid) 1px, transparent 1px);
  background-size: 64px 64px, 64px 64px;
}
/* .wrap composes with section/.hero, so each rule may only set ONE axis --
   a `padding` shorthand here would silently zero the other rule's axis. */
.wrap { max-width:1080px; margin:0 auto; padding-inline:24px; }

/* ---------- shared type ---------- */
.mono { font-family:var(--mono); font-variant-numeric:tabular-nums; }
.eyebrow {
  font-family:var(--mono); font-size:11px; letter-spacing:.22em;
  text-transform:uppercase; color:var(--faint);
}
.rule { height:1px; background:var(--line); margin:0; border:0; }
.num { font-family:var(--mono); font-variant-numeric:tabular-nums; text-align:right; white-space:nowrap; }

/* ---------- act chrome ---------- */
section { padding-block:78px 8px; }
.act-head { display:flex; align-items:baseline; gap:14px; margin-bottom:22px; }
.act-no {
  font-family:var(--mono); font-size:11px; letter-spacing:.2em;
  color:var(--ember); border:1px solid var(--ember-dim);
  padding:3px 7px; border-radius:4px;
}
.act-title { font-size:19px; font-weight:640; letter-spacing:-.015em; margin:0; }
.act-sub { color:var(--dim); font-size:13.5px; margin-left:auto; text-align:right; }

/* ---------- 01 verdict ---------- */
.hero { min-height:88vh; display:flex; flex-direction:column; justify-content:center; padding-block:64px 40px; }
.hero .eyebrow { margin-bottom:26px; }
.headline {
  font-family:var(--mono); font-weight:600; letter-spacing:-.045em; line-height:.9;
  font-size:clamp(64px, 15vw, 168px); margin:0;
  background:linear-gradient(175deg, var(--ink) 30%, var(--ember));
  -webkit-background-clip:text; background-clip:text; color:transparent;
}
.headline .cur { color:var(--ember); -webkit-text-fill-color:var(--ember); font-size:.42em; vertical-align:.62em; margin-right:.06em; }
.verdict { font-size:19px; max-width:46ch; margin:26px 0 0; color:var(--ink); line-height:1.5; }
.verdict b { color:var(--ember); font-weight:640; }
.caveat { color:var(--dim); font-size:13.5px; max-width:52ch; margin:14px 0 0; }

.instruments { display:grid; grid-template-columns:repeat(4,1fr); margin-top:52px; border-top:1px solid var(--line); }
.inst { padding:20px 20px 20px 0; border-right:1px solid var(--line); }
.inst:last-child { border-right:0; }
.inst .k { font-family:var(--mono); font-size:10.5px; letter-spacing:.16em; text-transform:uppercase; color:var(--faint); }
.inst .v { font-family:var(--mono); font-size:28px; font-weight:600; letter-spacing:-.03em; margin-top:9px; }
.inst .n { font-size:12.5px; color:var(--dim); margin-top:4px; }
.inst.alert .v { color:var(--alert); }
.inst.good  .v { color:var(--signal); }

.scrollcue { margin-top:46px; display:flex; align-items:center; gap:10px; color:var(--faint); }
.scrollcue i { display:block; width:26px; height:1px; background:var(--faint); animation:slide 2.4s ease-in-out infinite; }
@keyframes slide { 0%,100%{transform:translateX(0);opacity:.4} 50%{transform:translateX(9px);opacity:1} }

/* ---------- 02 burn ribbon ---------- */
.ribbon { background:var(--panel); border:1px solid var(--line); border-radius:var(--r); padding:18px 18px 10px; overflow:hidden; }
.ribbon svg { display:block; width:100%; height:auto; }
.ribbon .stroke { fill:none; stroke:var(--ember); stroke-width:1.6; vector-effect:non-scaling-stroke;
  stroke-dasharray:2600; stroke-dashoffset:2600; animation:draw 1.5s cubic-bezier(.4,0,.2,1) forwards .15s; }
@keyframes draw { to { stroke-dashoffset:0; } }
.ribbon .area { fill:url(#emberfade); opacity:0; animation:fade .9s ease forwards .75s; }
@keyframes fade { to { opacity:1; } }
.ribbon .gridline { stroke:var(--line); stroke-width:1; vector-effect:non-scaling-stroke; }
.ribbon .thresh { stroke:var(--gold); stroke-width:1; stroke-dasharray:5 4; vector-effect:non-scaling-stroke; opacity:0; animation:fade .6s ease forwards 1.3s; }
/* Markers and labels live in an HTML layer, not the SVG: the plot is stretched
   with preserveAspectRatio="none" so it fills any width, which would squash
   SVG text into illegibility and turn circles into ellipses. */
.ribbon-plot { position:relative; }
.ribbon-plot svg { display:block; width:100%; height:190px; }
.hit {
  position:absolute; width:9px; height:9px; margin:-4.5px 0 0 -4.5px;
  border-radius:50%; background:var(--alert); opacity:0;
  animation:pop .45s cubic-bezier(.34,1.56,.64,1) forwards;
}
.hit::after {
  content:''; position:absolute; inset:-3px; border-radius:50%;
  border:1px solid var(--alert); animation:pulse 2.8s ease-out infinite;
}
@keyframes pop { from{opacity:0;transform:scale(.2)} to{opacity:1;transform:scale(1)} }
@keyframes pulse { 0%{transform:scale(.6);opacity:.8} 100%{transform:scale(2.6);opacity:0} }
.thresh-label {
  position:absolute; left:0; transform:translateY(-100%);
  font-family:var(--mono); font-size:10.5px; color:var(--gold);
  letter-spacing:.06em; padding-bottom:3px; white-space:nowrap;
  opacity:0; animation:fade .6s ease forwards 1.2s;
}
.ribbon-axis { display:flex; justify-content:space-between; font-family:var(--mono); font-size:10.5px; color:var(--faint); padding-top:10px; }
.legend { display:flex; gap:22px; flex-wrap:wrap; margin-top:14px; font-size:12.5px; color:var(--dim); }
.legend span { display:flex; align-items:center; gap:8px; }
.dot { width:8px; height:8px; border-radius:50%; display:inline-block; flex:none; }
.dash { width:18px; border-top:2px dashed var(--gold); display:inline-block; flex:none; }

/* ---------- 03 ledger ---------- */
.cols { display:grid; grid-template-columns:1.35fr 1fr; gap:16px; align-items:start; }
.panel { background:var(--panel); border:1px solid var(--line); border-radius:var(--r); overflow:hidden; }
.panel-h {
  display:flex; justify-content:space-between; align-items:center;
  padding:13px 16px; border-bottom:1px solid var(--line); background:var(--bg2);
}
.panel-h .t { font-family:var(--mono); font-size:11px; letter-spacing:.18em; text-transform:uppercase; color:var(--dim); }
.panel-h .m { font-family:var(--mono); font-size:11px; color:var(--faint); }
.tabs { display:flex; gap:2px; padding:10px 12px 0; border-bottom:1px solid var(--line); background:var(--bg2); }
.tabs label {
  font-family:var(--mono); font-size:11px; letter-spacing:.12em; text-transform:uppercase;
  padding:8px 13px; border-radius:6px 6px 0 0; color:var(--faint); cursor:pointer;
  border:1px solid transparent; border-bottom:0; transition:color .18s, background .18s;
}
.tabs label:hover { color:var(--ink); }
input[name=tab] { position:absolute; opacity:0; pointer-events:none; }
#t1:checked ~ .tabs label[for=t1],
#t2:checked ~ .tabs label[for=t2],
#t3:checked ~ .tabs label[for=t3] { color:var(--ember); background:var(--panel); border-color:var(--line); }
.tabpane { display:none; }
#t1:checked ~ .panes .p1,
#t2:checked ~ .panes .p2,
#t3:checked ~ .panes .p3 { display:block; animation:rise .32s cubic-bezier(.2,.8,.2,1); }
@keyframes rise { from{opacity:0;transform:translateY(6px)} to{opacity:1;transform:none} }

.row { display:grid; grid-template-columns:1fr auto; gap:12px; padding:11px 16px; border-bottom:1px solid var(--line);
  position:relative; transition:background .16s; }
.row:last-child { border-bottom:0; }
.row:hover { background:var(--bg2); }
.row .lhs { min-width:0; }
.row .nm { font-size:14px; font-weight:550; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.row .sub { font-family:var(--mono); font-size:11px; color:var(--faint); margin-top:3px; }
.row .val { font-family:var(--mono); font-size:15px; font-variant-numeric:tabular-nums; text-align:right; }
.row .val small { display:block; font-size:10.5px; color:var(--faint); margin-top:3px; letter-spacing:.05em; }
.prop { grid-column:1/-1; height:2px; background:var(--line); border-radius:2px; overflow:hidden; margin-top:9px; }
.prop i { display:block; height:100%; background:var(--ember); transform-origin:left; transform:scaleX(0);
  animation:grow .8s cubic-bezier(.2,.8,.2,1) forwards; animation-delay:calc(var(--i,0) * 55ms); }
@keyframes grow { to { transform:scaleX(1); } }

/* segment meter (28 cells) */
.meterbox { padding:15px 16px; border-bottom:1px solid var(--line); }
.meterbox:last-child { border-bottom:0; }
.meter-top { display:flex; justify-content:space-between; align-items:baseline; margin-bottom:9px; }
.meter-top .nm { font-size:13.5px; font-weight:550; }
.meter-top .pct { font-family:var(--mono); font-size:17px; font-weight:600; }
.segs { display:flex; gap:2px; }
.segs i {
  flex:1; height:16px; border-radius:1.5px; background:var(--line);
  opacity:0; animation:seg .3s ease forwards; animation-delay:calc(var(--s) * 22ms);
}
.segs i.on { background:var(--signal); }
.segs i.mid { background:var(--gold); }
.segs i.low { background:var(--alert); }
@keyframes seg { to { opacity:1; } }
.meter-note { font-family:var(--mono); font-size:10.5px; color:var(--faint); margin-top:8px; letter-spacing:.04em; }
.meter-note.bad { color:var(--alert); }

/* ---------- 04 refusals ---------- */
.strip { display:flex; flex-direction:column; }
.ref {
  display:grid; grid-template-columns:96px 1fr auto; gap:14px; align-items:center;
  padding:12px 16px; border-bottom:1px solid var(--line); transition:background .16s;
}
.ref:last-child { border-bottom:0; }
.ref:hover { background:var(--bg2); }
.ref .when { font-family:var(--mono); font-size:12px; color:var(--dim); }
.ref .track { height:5px; background:var(--line); border-radius:3px; overflow:hidden; }
.ref .track i { display:block; height:100%; background:linear-gradient(90deg, var(--ember-dim), var(--alert));
  transform-origin:left; transform:scaleX(0); animation:grow .7s cubic-bezier(.2,.8,.2,1) forwards;
  animation-delay:calc(var(--i,0) * 45ms); }
.ref .amt { font-family:var(--mono); font-size:13px; }
.ref .amt small { color:var(--faint); }

/* ---------- 05 coverage ---------- */
.cov { display:grid; grid-template-columns:repeat(auto-fit,minmax(230px,1fr)); gap:12px; }
.covcard { background:var(--panel); border:1px solid var(--line); border-radius:var(--r); padding:15px 16px; }
.covcard .nm { font-family:var(--mono); font-size:13px; font-weight:600; }
.badge { display:inline-block; font-family:var(--mono); font-size:10px; letter-spacing:.12em; text-transform:uppercase;
  padding:3px 7px; border-radius:4px; margin-top:9px; border:1px solid; }
.badge.ok   { color:var(--signal); border-color:var(--signal); }
.badge.part { color:var(--gold);   border-color:var(--gold); }
.badge.off  { color:var(--faint);  border-color:var(--line2); }
.covcard .n { font-size:12.5px; color:var(--dim); margin-top:10px; line-height:1.45; }

footer { margin-block:70px 90px; padding-block-start:26px; border-top:1px solid var(--line); color:var(--dim); font-size:13px; line-height:1.6; }
footer b { color:var(--ink); }
footer .sig { font-family:var(--mono); font-size:11px; color:var(--faint); letter-spacing:.12em; margin-top:18px; text-transform:uppercase; }

/* ---------- reveal ----------
   Content is visible by default and only hidden once the script has confirmed
   it can reveal it again (the .js class is set by that script). Gating
   visibility on an animation is how a report ends up blank: a scroll-driven
   `animation-range` that resolves oddly on a tall section leaves it stuck at
   opacity 0, with the data present in the DOM but unreadable. */
@media (prefers-reduced-motion: no-preference) {
  .js .reveal { opacity:0; transform:translateY(24px);
    transition:opacity .55s ease, transform .55s cubic-bezier(.2,.8,.2,1); }
  .js .reveal.in { opacity:1; transform:none; }
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior:auto; }
  *, *::before, *::after { animation:none !important; transition:none !important; }
  .prop i, .ref .track i { transform:scaleX(1) !important; }
  .segs i { opacity:1 !important; }
  .ribbon .stroke { stroke-dashoffset:0 !important; }
  .ribbon .area, .ribbon .thresh, .ribbon .hit { opacity:1 !important; }
}

@media (max-width:860px) {
  .cols { grid-template-columns:1fr; }
  .instruments { grid-template-columns:repeat(2,1fr); }
  .inst:nth-child(2) { border-right:0; }
  .inst { padding-left:0; padding-right:16px; }
  .act-sub { display:none; }
  .ref { grid-template-columns:82px 1fr auto; }
}
"""

_JS = """
(function () {
  var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) return;

  // Only now is it safe to hide anything: this script is running, so it can
  // also put it back. Without JS the page stays fully readable.
  document.documentElement.classList.add('js');

  var revealIO = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) { e.target.classList.add('in'); revealIO.unobserve(e.target); }
    });
  }, { rootMargin: '0px 0px -8% 0px', threshold: 0.01 });
  document.querySelectorAll('.reveal').forEach(function (el) { revealIO.observe(el); });

  // Anything still hidden after load (observer never fired, tab restored
  // mid-page, print) is shown unconditionally.
  window.addEventListener('load', function () {
    setTimeout(function () {
      document.querySelectorAll('.reveal:not(.in)').forEach(function (el) {
        if (el.getBoundingClientRect().top < window.innerHeight) el.classList.add('in');
      });
    }, 400);
  });

  // Count-up on the headline figure. Text is already correct in the DOM, so
  // if anything here fails the reader still sees the right number.
  function countUp(el) {
    var target = parseFloat(el.dataset.value || '0');
    var prefix = el.dataset.prefix || '';
    var dp = parseInt(el.dataset.dp || '0', 10);
    var dur = 1400, t0 = null;
    function frame(t) {
      if (t0 === null) t0 = t;
      var p = Math.min((t - t0) / dur, 1);
      var eased = 1 - Math.pow(1 - p, 4);
      el.textContent = prefix + (target * eased).toLocaleString(undefined, {
        minimumFractionDigits: dp, maximumFractionDigits: dp
      });
      if (p < 1) requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  // Decode effect for the small mono readouts.
  var GLYPHS = '0123456789ABCDEF#$%&';
  function decode(el) {
    var final = el.textContent, n = final.length, step = 0;
    var iv = setInterval(function () {
      step++;
      var out = '';
      for (var i = 0; i < n; i++) {
        if (i < step * 1.6) { out += final[i]; }
        else if (final[i] === ' ') { out += ' '; }
        else { out += GLYPHS[(Math.random() * GLYPHS.length) | 0]; }
      }
      el.textContent = out;
      if (step * 1.6 >= n) { clearInterval(iv); el.textContent = final; }
    }, 34);
  }

  var seen = new WeakSet();
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (!e.isIntersecting || seen.has(e.target)) return;
      seen.add(e.target);
      if (e.target.dataset.value !== undefined) countUp(e.target);
      else decode(e.target);
    });
  }, { threshold: 0.4 });

  document.querySelectorAll('[data-value], [data-decode]').forEach(function (el) {
    io.observe(el);
  });
})();
"""


# --------------------------------------------------------------------------
# helpers


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _short_project(path: Optional[str]) -> str:
    if not path or path == "(no project)":
        return "—"
    return path.rstrip("/").split("/")[-1] or path


def _smooth_path(points) -> str:
    """A gently smoothed polyline through (x, y) points."""
    if not points:
        return ""
    if len(points) == 1:
        return "M {:.1f} {:.1f}".format(*points[0])
    out = ["M {:.1f} {:.1f}".format(*points[0])]
    for i in range(len(points) - 1):
        x0, y0 = points[i]
        x1, y1 = points[i + 1]
        mx = (x0 + x1) / 2
        out.append("C {:.1f} {:.1f} {:.1f} {:.1f} {:.1f} {:.1f}".format(mx, y0, mx, y1, x1, y1))
    return " ".join(out)


def _segments(fraction: Optional[float], count: int = 28) -> str:
    """V1's 28-cell meter: filled cells coloured by how healthy the value is."""
    if fraction is None:
        fraction = 0.0
    lit = int(round(max(0.0, min(1.0, fraction)) * count))
    klass = "on" if fraction >= 0.8 else ("mid" if fraction >= 0.5 else "low")
    cells = []
    for i in range(count):
        on = " {}".format(klass) if i < lit else ""
        cells.append('<i class="{}" style="--s:{}"></i>'.format(on.strip(), i))
    return '<div class="segs">{}</div>'.format("".join(cells))


# --------------------------------------------------------------------------
# acts


def _act_verdict(grand, reports, saved, window, generated) -> str:
    limits_n = len(reports)
    if limits_n:
        median = sorted(r.tokens_before for r in reports)[limits_n // 2]
        verdict = (
            "You were refused <b>{} times</b>. It typically happened after "
            "<b>{} tokens</b> inside a {}-hour block.".format(
                limits_n, human_tokens(median), analyse.WINDOW_HOURS
            )
        )
        inst_limit = (
            '<div class="inst alert"><div class="k">Refusals</div>'
            '<div class="v">{}</div><div class="n">after ~{} typically</div></div>'
        ).format(limits_n, human_tokens(median))
    else:
        verdict = "No rate limits were recorded in this window."
        inst_limit = (
            '<div class="inst good"><div class="k">Refusals</div>'
            '<div class="v">0</div><div class="n">none recorded</div></div>'
        )

    return """
<section class="hero wrap">
  <div class="eyebrow">agentmeter &middot; flight recorder &middot; {window}</div>
  <h1 class="headline"><span class="cur">$</span><span data-value="{cost_raw}" data-dp="2">{cost}</span></h1>
  <p class="verdict">of work at pay-as-you-go rates. {verdict}</p>
  <p class="caveat">This is not a bill. On a subscription you were not charged it &mdash;
     it is what the same tokens would have cost per-token, which is the value you drew from your plan.</p>
  <div class="instruments">
    <div class="inst"><div class="k">Tokens</div><div class="v" data-decode>{tokens}</div><div class="n">across {sessions} sessions</div></div>
    <div class="inst good"><div class="k">Saved by cache</div><div class="v" data-decode>{saved}</div><div class="n">vs full input rate</div></div>
    {inst_limit}
    <div class="inst"><div class="k">Generated</div><div class="v" style="font-size:19px">{gen}</div><div class="n">from local logs only</div></div>
  </div>
  <div class="scrollcue"><i></i><span class="eyebrow">scroll for the record</span></div>
</section>
""".format(
        window=_esc(window),
        cost_raw="{:.2f}".format(grand.cost),
        cost=_esc(money(grand.cost).lstrip("$")),
        verdict=verdict,
        tokens=_esc(human_tokens(grand.total_tokens)),
        sessions=grand.session_count,
        saved=_esc(money(saved)),
        inst_limit=inst_limit,
        gen=_esc(generated),
    )


def _act_burn(windows, reports) -> str:
    if not windows:
        return ""

    W, H, PAD = 1000.0, 210.0, 10.0
    peak = max(w.tokens for w in windows) or 1
    n = len(windows)
    step = W / max(n - 1, 1)

    points = [
        (i * step, H - PAD - (w.tokens / peak) * (H - PAD * 2))
        for i, w in enumerate(windows)
    ]
    line = _smooth_path(points)
    area = "{} L {:.1f} {:.1f} L 0 {:.1f} Z".format(line, W, H, H)

    gridlines = "".join(
        '<line class="gridline" x1="0" y1="{y:.1f}" x2="{w}" y2="{y:.1f}"/>'.format(
            y=PAD + (H - PAD * 2) * f, w=W
        )
        for f in (0, 0.5, 1)
    )

    # Threshold drawn from the median burn before a real refusal -- evidence,
    # not a guess at the plan's ceiling. The line is SVG (it stretches); the
    # label is HTML (it must stay legible).
    thresh = thresh_label = ""
    if reports:
        median = sorted(r.tokens_before for r in reports)[len(reports) // 2]
        if median and median <= peak * 1.6:
            y = H - PAD - (min(median, peak) / peak) * (H - PAD * 2)
            thresh = '<line class="thresh" x1="0" y1="{y:.1f}" x2="{w}" y2="{y:.1f}"/>'.format(
                y=y, w=W
            )
            thresh_label = (
                '<div class="thresh-label" style="top:{pct:.2f}%">'
                "typical refusal &asymp; {lbl}</div>"
            ).format(pct=(y / H) * 100, lbl=_esc(human_tokens(median)))

    hits = []
    for i, w in enumerate(windows):
        if not w.limit_events:
            continue
        x, y = points[i]
        hits.append(
            '<i class="hit" style="left:{lx:.3f}%;top:{ty:.2f}%;'
            'animation-delay:{d:.2f}s"></i>'.format(
                lx=(x / W) * 100, ty=(y / H) * 100, d=0.9 + i * 0.03
            )
        )

    first, last = windows[0].start, windows[-1].start
    hit_blocks = sum(1 for w in windows if w.limit_events)

    return """
<section class="wrap reveal">
  <div class="act-head">
    <span class="act-no">02</span><h2 class="act-title">The burn</h2>
    <span class="act-sub">{n} blocks of {hours}h &middot; peak {peak}</span>
  </div>
  <div class="ribbon">
    <div class="ribbon-plot">
      <svg viewBox="0 0 {W:.0f} {H:.0f}" preserveAspectRatio="none" role="img"
           aria-label="Token usage per {hours}-hour block, with rate limits marked">
        <defs><linearGradient id="emberfade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="var(--ember)" stop-opacity=".38"/>
          <stop offset="100%" stop-color="var(--ember)" stop-opacity="0"/>
        </linearGradient></defs>
        {gridlines}
        <path class="area" d="{area}"/>
        <path class="stroke" d="{line}"/>
        {thresh}
      </svg>
      {thresh_label}
      {hits}
    </div>
    <div class="ribbon-axis"><span>{first}</span><span>{last}</span></div>
  </div>
  <div class="legend">
    <span><i class="dot" style="background:var(--ember)"></i> tokens per {hours}h block</span>
    <span><i class="dot" style="background:var(--alert)"></i> {hit_blocks} block(s) where you were refused</span>
    {legend_thresh}
  </div>
</section>
""".format(
        n=len(windows),
        hours=analyse.WINDOW_HOURS,
        peak=_esc(human_tokens(peak)),
        W=W,
        H=H,
        gridlines=gridlines,
        area=area,
        line=line,
        thresh=thresh,
        thresh_label=thresh_label,
        hits="".join(hits),
        first=_esc(first.strftime("%d %b %H:%M")),
        last=_esc(last.strftime("%d %b %H:%M")),
        hit_blocks=hit_blocks,
        legend_thresh=(
            '<span><i class="dash"></i> where refusals typically began</span>'
            if thresh
            else ""
        ),
    )


def _ledger_rows(buckets, total_cost, label_fn=lambda b: b.key) -> str:
    rows = []
    for i, bucket in enumerate(buckets):
        share = (bucket.cost / total_cost) if total_cost else 0
        value = "unpriced" if (bucket.unpriced_records and not bucket.cost) else money(bucket.cost)
        rows.append(
            '<div class="row" style="--i:{i}">'
            '<div class="lhs"><div class="nm">{name}</div>'
            '<div class="sub">{sessions} sessions &middot; {tokens} tokens</div></div>'
            '<div class="val">{value}<small>{share:.0f}%</small></div>'
            '<div class="prop"><i style="width:{share:.1f}%"></i></div>'
            "</div>".format(
                i=i,
                name=_esc(label_fn(bucket)),
                sessions=bucket.session_count,
                tokens=_esc(human_tokens(bucket.total_tokens)),
                value=_esc(value),
                share=share * 100,
            )
        )
    return "".join(rows) or '<div class="row"><div class="lhs">no data</div><div class="val">—</div></div>'


def _act_ledger(records, stats, table) -> str:
    grand = usage.totals(records, table)
    by_tool = usage.aggregate(records, "tool", table)
    by_model = usage.aggregate(records, "model", table)[:8]
    by_project = usage.aggregate(records, "project", table)[:8]

    meters = []
    for s in stats:
        hit = s.hit_rate
        note, note_cls = "", ""
        if s.saved < 0:
            note = "// writes never read back — a net loss"
            note_cls = " bad"
        elif hit is not None and hit < 0.5:
            note = "// prefix keeps changing; every turn re-pays full rate"
            note_cls = " bad"
        elif hit is not None:
            note = "// saved {} against full input rate".format(money(s.saved))
        meters.append(
            '<div class="meterbox">'
            '<div class="meter-top"><span class="nm">{name}</span>'
            '<span class="pct">{pct}</span></div>{segs}'
            '<div class="meter-note{ncls}">{note}</div></div>'.format(
                name=_esc(s.key),
                pct=_esc("{:.0%}".format(hit) if hit is not None else "—"),
                segs=_segments(hit),
                note=_esc(note),
                ncls=note_cls,
            )
        )

    return """
<section class="wrap reveal">
  <div class="act-head">
    <span class="act-no">03</span><h2 class="act-title">The ledger</h2>
    <span class="act-sub">{total} across {sessions} sessions</span>
  </div>
  <div class="cols">
    <div class="panel">
      <input type="radio" name="tab" id="t1" checked><input type="radio" name="tab" id="t2"><input type="radio" name="tab" id="t3">
      <div class="tabs"><label for="t1">Tool</label><label for="t2">Model</label><label for="t3">Project</label></div>
      <div class="panes">
        <div class="tabpane p1">{tools}</div>
        <div class="tabpane p2">{models}</div>
        <div class="tabpane p3">{projects}</div>
      </div>
    </div>
    <div class="panel">
      <div class="panel-h"><span class="t">Cache</span><span class="m">28-seg &middot; hit rate</span></div>
      {meters}
    </div>
  </div>
</section>
""".format(
        total=_esc(money(grand.cost)),
        sessions=grand.session_count,
        tools=_ledger_rows(by_tool, grand.cost),
        models=_ledger_rows(by_model, grand.cost),
        projects=_ledger_rows(by_project, grand.cost, lambda b: _short_project(b.key)),
        meters="".join(meters)
        or '<div class="meterbox"><div class="meter-note">no priced usage</div></div>',
    )


def _act_refusals(reports) -> str:
    if not reports:
        return ""
    peak = max(r.tokens_before for r in reports) or 1
    rows = []
    for i, r in enumerate(reports[-14:]):
        rows.append(
            '<div class="ref" style="--i:{i}">'
            '<span class="when">{when}</span>'
            '<span class="track"><i style="width:{pct:.1f}%"></i></span>'
            '<span class="amt">{tokens} <small>/ {money}</small></span>'
            "</div>".format(
                i=i,
                when=_esc(r.event.ts.astimezone().strftime("%d %b %H:%M")),
                pct=(r.tokens_before / peak) * 100,
                tokens=_esc(human_tokens(r.tokens_before)),
                money=_esc(money(r.cost_before)),
            )
        )
    return """
<section class="wrap reveal">
  <div class="act-head">
    <span class="act-no">04</span><h2 class="act-title">Refusals</h2>
    <span class="act-sub">usage in the {hours}h before each</span>
  </div>
  <div class="panel"><div class="strip">{rows}</div></div>
  <p class="caveat">Your plan&rsquo;s ceiling is written nowhere on disk. This is your own burn
     next to the moments you were actually refused &mdash; evidence, not a percentage of a limit.</p>
</section>
""".format(hours=analyse.WINDOW_HOURS, rows="".join(rows))


def _act_coverage(statuses) -> str:
    cards = []
    for s in statuses:
        if not s.installed:
            badge, cls = "not installed", "off"
        elif s.parses_usage:
            badge, cls = "fully measured", "ok"
        else:
            badge, cls = "partial", "part"
        cards.append(
            '<div class="covcard"><div class="nm">{name}</div>'
            '<span class="badge {cls}">{badge}</span>'
            '<div class="n">{note}</div></div>'.format(
                name=_esc(s.tool), cls=cls, badge=_esc(badge), note=_esc(s.note)
            )
        )
    return """
<section class="wrap reveal">
  <div class="act-head">
    <span class="act-no">05</span><h2 class="act-title">What this covers</h2>
    <span class="act-sub">and what it does not</span>
  </div>
  <div class="cov">{cards}</div>
</section>
""".format(cards="".join(cards))


# --------------------------------------------------------------------------


def build(scan_result, days: int = 30, prices=None) -> str:
    table = prices if prices is not None else pricing.load_prices()
    records = usage.within_days(scan_result.records, days)
    events = usage.within_days(scan_result.events, days)

    grand = usage.totals(records, table)
    reports = analyse.limit_reports(records, events, prices=table)
    stats = analyse.cache_stats(records, prices=table)
    windows = analyse.burn_windows(records, events, prices=table)
    saved = sum(s.saved for s in stats)

    window = "last {} days".format(days) if days else "all time"
    generated = _dt.datetime.now().astimezone().strftime("%d %b %H:%M")

    body = "".join(
        [
            _act_verdict(grand, reports, saved, window, generated),
            _act_burn(windows[-64:], reports),
            _act_ledger(records, stats, table),
            _act_refusals(reports),
            _act_coverage(scan_result.statuses),
            """
<footer class="wrap">
  <b>API-equivalent is not a bill.</b> On a subscription you were not charged it.
  Models with no price on file are excluded from totals rather than counted as free,
  and tools that do not report tokens are counted as sessions only.
  Prices verified {verified}.
  <div class="sig">generated locally &middot; no data left this machine</div>
</footer>
""".format(verified=_esc(pricing.PRICES_VERIFIED)),
        ]
    )

    return "\n".join(
        [
            "<title>agentmeter &middot; flight recorder</title>",
            "<style>{}</style>".format(_CSS),
            body,
            "<script>{}</script>".format(_JS),
        ]
    )
