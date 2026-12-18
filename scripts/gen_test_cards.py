import random, math, sys, os
out = sys.argv[1]
N = 36
def pal(r):
    h = r.randrange(360)
    return h, (h + r.choice([40, 120, 180, 200])) % 360, (h + r.choice([60, 150, 240])) % 360
def hsl(h, s, l): return f"hsl({h%360},{s}%,{l}%)"
def moon(r, h):
    x, y, R = r.randint(40, 160), r.randint(40, 100), r.randint(18, 34)
    return f'<circle cx="{x}" cy="{y}" r="{R}" fill="{hsl(h,90,85)}"/><circle cx="{x+R*.35}" cy="{y-R*.2}" r="{R*.85}" fill="{hsl(h+200,60,25)}" opacity=".85"/>'
def ladder(r, h):
    x = r.randint(40, 150); top = r.randint(20, 90)
    s = f'<line x1="{x}" y1="{top}" x2="{x}" y2="250" stroke="#f5e9c8" stroke-width="3"/><line x1="{x+22}" y1="{top}" x2="{x+22}" y2="250" stroke="#f5e9c8" stroke-width="3"/>'
    for y in range(top + 10, 250, 18): s += f'<line x1="{x}" y1="{y}" x2="{x+22}" y2="{y}" stroke="#f5e9c8" stroke-width="3"/>'
    return s + f'<ellipse cx="{x+11}" cy="{top-6}" rx="22" ry="9" fill="#fff" opacity=".8"/>'
def house(r, h):
    x, y = r.randint(40, 120), r.randint(120, 170)
    s = f'<rect x="{x}" y="{y}" width="60" height="45" fill="{hsl(h+30,50,45)}"/><polygon points="{x-6},{y} {x+30},{y-30} {x+66},{y}" fill="{hsl(h+200,60,30)}"/><rect x="{x+22}" y="{y+18}" width="16" height="27" fill="#ffd23f"/>'
    for lx in (x + 8, x + 44): s += f'<line x1="{lx}" y1="{y+45}" x2="{lx+r.randint(-14,14)}" y2="{y+85}" stroke="#222" stroke-width="3"/>'
    return s
def fish(r, h):
    x, y = r.randint(40, 150), r.randint(60, 170)
    return f'<ellipse cx="{x}" cy="{y}" rx="30" ry="14" fill="{hsl(h+160,70,60)}"/><polygon points="{x+28},{y} {x+48},{y-14} {x+48},{y+14}" fill="{hsl(h+160,70,50)}"/><circle cx="{x-16}" cy="{y-3}" r="3" fill="#111"/>'
def eye(r, h):
    x, y = r.randint(50, 150), r.randint(80, 200)
    return f'<ellipse cx="{x}" cy="{y}" rx="26" ry="14" fill="#fff"/><circle cx="{x+r.randint(-6,6)}" cy="{y}" r="9" fill="{hsl(h+180,70,35)}"/><circle cx="{x}" cy="{y}" r="4" fill="#111"/>'
def key(r, h):
    x, y = r.randint(40, 110), r.randint(100, 200)
    return f'<circle cx="{x}" cy="{y}" r="14" fill="none" stroke="#ffd23f" stroke-width="5"/><line x1="{x+14}" y1="{y}" x2="{x+70}" y2="{y}" stroke="#ffd23f" stroke-width="5"/><line x1="{x+58}" y1="{y}" x2="{x+58}" y2="{y+12}" stroke="#ffd23f" stroke-width="5"/><line x1="{x+68}" y1="{y}" x2="{x+68}" y2="{y+10}" stroke="#ffd23f" stroke-width="5"/>'
def stairs(r, h):
    x, y = r.randint(10, 90), 230
    s = ''
    for i in range(6): s += f'<rect x="{x+i*18}" y="{y-i*22}" width="30" height="{22+i*22}" fill="{hsl(h+i*12,40,70-i*4)}"/>'
    return s
def tree(r, h):
    x = r.randint(50, 150)
    return f'<rect x="{x}" y="150" width="8" height="90" fill="#3b2a1a"/><circle cx="{x+4}" cy="140" r="30" fill="{hsl(h+100,50,35)}"/><circle cx="{x-12}" cy="125" r="6" fill="#fff"/><circle cx="{x+20}" cy="130" r="6" fill="#fff"/>'
def clock(r, h):
    x, y = r.randint(50, 150), r.randint(80, 190)
    return f'<circle cx="{x}" cy="{y}" r="22" fill="#fff" stroke="#222" stroke-width="3"/><line x1="{x}" y1="{y}" x2="{x}" y2="{y-14}" stroke="#222" stroke-width="3"/><line x1="{x}" y1="{y}" x2="{x+10}" y2="{y+4}" stroke="#222" stroke-width="3"/><path d="M{x-22} {y+10} Q{x-10} {y+60} {x-4} {y+70}" stroke="#fff" fill="none" stroke-width="5"/>'
def bird(r, h):
    x, y = r.randint(40, 150), r.randint(40, 130)
    return f'<path d="M{x} {y} Q{x+14} {y-16} {x+28} {y} Q{x+42} {y-16} {x+56} {y}" stroke="#111" fill="none" stroke-width="4"/>'
MOT = [moon, ladder, house, fish, eye, key, stairs, tree, clock, bird]
for i in range(N):
    r = random.Random(1000 + i)
    h1, h2, h3 = pal(r)
    s = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 280"><defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{hsl(h1,60,30)}"/><stop offset="1" stop-color="{hsl(h2,65,60)}"/></linearGradient></defs><rect width="200" height="280" fill="url(#g)"/>'
    for _ in range(r.randint(2, 4)):  # wobbly background blobs
        cx, cy = r.randint(0, 200), r.randint(0, 280)
        s += f'<circle cx="{cx}" cy="{cy}" r="{r.randint(15,50)}" fill="{hsl(h3,60,r.randint(30,70))}" opacity=".35"/>'
    s += f'<path d="M0 {r.randint(220,250)} Q70 {r.randint(180,215)} 120 {r.randint(220,245)} T200 {r.randint(215,245)} V280 H0Z" fill="{hsl(h1,45,14)}"/>'
    for m in r.sample(MOT, 3): s += m(r, h1)
    s += '</svg>'
    open(os.path.join(out, f"test_{i+1:02d}.svg"), 'w').write(s)
