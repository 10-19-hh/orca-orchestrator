"""Real resize_terminal on the real app, frame timer stopped. No size patching. Prints observations."""
import asyncio, collections, random, sys, json
sys.path[:0] = ["src", "tests"]

from test_yard_app import yard_app, ready, view, YardView, Bubble
stats = collections.Counter(); examples = []
depth = {"render": 0}
orig_rows, orig_line, orig_resize, orig_redraw = YardView._rows, YardView.render_line, YardView.on_resize, YardView.redraw
def rows(self):
    stats["rows"] += 1; return orig_rows(self)
def line(self, y):
    depth["render"] += 1
    try: out = orig_line(self, y)
    finally: depth["render"] -= 1
    if sum(s.cell_length for s in out) != self.size.width:
        stats["line width mismatch"] += 1
    return out
def redraw(self, force=False):
    if depth["render"]: stats["redraw inside render_line"] += 1
    return orig_redraw(self, force)
def resized(self, event):
    orig_resize(self, event)
    b = self.screen.query_one("#bubble", Bubble) if hasattr(self.screen, "place_bubble") else None
    if b is not None and b.display:
        right = b.styles.offset.x.value + b.box[0]
        stats["resize handled, bubble shown"] += 1
        if right > self.size.width:
            stats["bubble outside right after Resize"] += 1
            if len(examples) < 4: examples.append([right, self.size.width])
        elif b.styles.offset.x.value != self.bubble_anchor(*b.box)[0]:
            stats["bubble off its anchor right after Resize"] += 1
YardView._rows, YardView.render_line, YardView.on_resize, YardView.redraw = rows, line, resized, redraw
async def one(seed, kind):
    rng = random.Random(seed)
    app, *_ = yard_app("worker")
    async with app.run_test(size=(140, 36)) as pilot:
        await ready(pilot, app)
        y = view(app); y.pause()
        if kind == "text":
            y.color_mode = "text"; y.redraw(force=True)
        for step in range(8):
            y.actor.x = max(0, y.size.width - y.actor.size[0]); y.redraw()
            burst = {"single": 1, "text": 1, "burst": 5, "same": 2, "tiny": 1}[kind]
            size = None
            for _ in range(burst):
                if kind != "same" or size is None:
                    size = (rng.randrange(20, 60), rng.randrange(6, 14)) if kind == "tiny" and step % 2 else (rng.randrange(76, 160), rng.randrange(24, 45))
                if kind == "burst":
                    app._driver._size = size
                    from textual.geometry import Size
                    from textual.events import Resize
                    app.post_message(Resize(Size(*size), Size(*size)))
                else:
                    await pilot.resize_terminal(*size)
            await pilot.pause()
            before = stats["rows"]
            await pilot.pause(); await pilot.pause()
            stats["rows while idle"] += stats["rows"] - before
            stats["steps"] += 1
            if (y.geom.width, y.geom.height) != tuple(y.size): stats["settled: geom != size"] += 1
            if y.size.height and any(sum(s.cell_length for s in r) != y.size.width for r in y._strips): stats["settled: strip width"] += 1
            b = app.yard.query_one("#bubble", Bubble)
            if b.display and y.geom.fits and b.styles.offset.x.value + b.box[0] > y.size.width: stats["settled: bubble outside"] += 1
async def main():
    for kind in ("single", "burst", "same", "tiny", "text"):
        stats.clear(); examples.clear()
        for seed in range(6): await one(seed, kind)
        print(kind.ljust(7), json.dumps(dict(sorted(stats.items()))), examples, flush=True)
asyncio.run(main())
