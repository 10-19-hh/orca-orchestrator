"""After everything settled: is the bubble sized for the current width? Calls show_request again with the current width."""
import asyncio, sys, random, collections
sys.path[:0] = ["src", "tests"]
from test_yard_app import yard_app, ready, view, Bubble
async def main():
    c = collections.Counter(); ex = {}
    for seed in range(4):
        rng = random.Random(seed)
        app, *_ = yard_app("worker")
        async with app.run_test(size=(140, 36)) as pilot:
            await ready(pilot, app)
            y = view(app); y.pause()
            for w in [20, 140, 22, 30, 90, 40, 76, 120, 31, 60, 100, 25]:
                await pilot.resize_terminal(w, 30 if w >= 60 else 12)
                await pilot.pause(); await pilot.pause()
                b = app.yard.query_one("#bubble", Bubble)
                if not b.display: c["hidden"] += 1; continue
                got = tuple(b.box)
                off = b.styles.offset.x.value + got[0] > y.size.width
                b.show_request(app.yard.book.bubble(), y.size.width)
                want = tuple(b.box)
                key = ("stale" if got != want else "current") + (" outside" if off else " inside") + (" fits" if y.geom.fits else " no-yard")
                c[key] += 1; ex.setdefault(key, (w, y.size.width, got, want))
    print(dict(c)); [print(k, v) for k, v in ex.items()]
asyncio.run(main())
