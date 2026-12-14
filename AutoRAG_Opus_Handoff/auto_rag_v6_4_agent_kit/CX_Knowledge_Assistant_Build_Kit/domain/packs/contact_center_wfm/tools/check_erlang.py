"""Independent check of the queueing maths documented in definitions.yaml v2.0
against the reference vectors in plugins/SPEC.md. stdlib only. Run: python3 -I check_erlang.py"""
import math

def erlang_b(a, n):
    inv = 1.0
    for j in range(1, n + 1):
        inv = 1.0 + inv * j / a
    return 1.0 / inv

def erlang_c(a, n):
    if n <= a:
        return 1.0
    b = erlang_b(a, n)
    return n * b / (n - a * (1 - b))

def metrics(vol, aht, thr, interval=1800, conc=1):
    a = vol * (aht / conc) / interval
    return a

def sl_asa(a, n, aht, thr):
    pw = erlang_c(a, n)
    sl = 1 - pw * math.exp(-(n - a) * thr / aht)
    asa = pw * aht / (n - a)
    return pw, sl, asa

def required(vol, aht, thr, target, interval=1800):
    a = vol * aht / interval
    n = int(math.floor(a)) + 1
    while True:
        pw, sl, asa = sl_asa(a, n, aht, thr)
        if sl >= target:
            return n, a, pw, sl, asa, a / n
        n += 1

VECTORS = [  # vol, aht, thr, target, agents, SL%, ASA, Pwait, occ%
    (100, 300, 20, 0.80, 21, 82.63, 16.05, 0.2318, 79.37),
    (250, 360, 15, 0.90, 60, 92.27, 4.22, 0.1173, 83.33),
    (20, 420, 20, 0.85, 8, 89.52, 15.48, 0.1228, 58.33),
]
ok = True
for v in VECTORS:
    n, a, pw, sl, asa, occ = required(*v[:4])
    good = (n == v[4] and abs(sl * 100 - v[5]) <= 0.01 and abs(asa - v[6]) <= 0.01
            and abs(pw - v[7]) <= 0.00005 and abs(occ * 100 - v[8]) <= 0.01)
    ok &= good
    print(f"Erlang C vol={v[0]} aht={v[1]} thr={v[2]} tgt={v[3]}: N={n} SL={sl*100:.2f}% ASA={asa:.2f}s "
          f"Pw={pw:.4f} occ={occ*100:.2f}%  expected N={v[4]} SL={v[5]} ASA={v[6]} Pw={v[7]} occ={v[8]} -> {'PASS' if good else 'FAIL'}")

# Erlang B reference: 10 erlangs, 15 lines -> about 0.0365 (standard table value)
b = erlang_b(10, 15); g = abs(b - 0.0365) < 0.0005; ok &= g
print(f"Erlang B(10E,15)={b:.4f} expected ~0.0365 -> {'PASS' if g else 'FAIL'}")

# Erlang A by birth-death chain (death rate min(k,n)*mu + max(k-n,0)*theta).
# Checks: theta->0 approaches Erlang C; flow balance lam*(1-Pab) = mu*E[busy agents];
# Little on the queue gives lam*Pab = theta*Lq, i.e. P(Ab) = theta*E[W] (Gans/Koole/Mandelbaum; Erlang A note).
def erlang_a(lam, mu, theta, n, cap=4000):
    p = [1.0]
    for k in range(1, cap):
        p.append(p[-1] * lam / (min(k, n) * mu + max(k - n, 0) * theta))
        if p[-1] < 1e-300: break
    z = sum(p); p = [x / z for x in p]
    pwait = sum(p[n:])
    busy = sum(p[k] * min(k, n) for k in range(len(p)))
    lq = sum(p[k] * (k - n) for k in range(n, len(p)))
    pab_flow = 1 - mu * busy / lam
    ew = lq / lam                      # Little on the queue: E[W] over all arrivals (actual wait)
    return pwait, ew, pab_flow, lq
lam, mu, n = 100 / 1800, 1 / 300, 21
a = lam / mu
pw_c = erlang_c(a, n)
pw_a, ew, pab, lq = erlang_a(lam, mu, 1e-9, n)
g = abs(pw_a - pw_c) < 1e-4; ok &= g
print(f"Erlang A theta->0: P(wait)={pw_a:.4f} vs Erlang C {pw_c:.4f} -> {'PASS' if g else 'FAIL'}")
theta = 1 / 120
pw_a, ew, pab, lq = erlang_a(lam, mu, theta, n)
g = abs(pab - theta * ew) < 1e-6 and pab < 0.05 and pw_a < pw_c; ok &= g
print(f"Erlang A theta=1/120s: P(wait)={pw_a:.4f} (<C {pw_c:.4f}), E[W]={ew:.2f}s, P(Ab) flow={pab:.5f}, theta*E[W]={theta*ew:.5f} -> {'PASS' if g else 'FAIL'}")

# Square-root staffing sanity: N ~ A + beta*sqrt(A); for A=17.5 (vector 1) N=21 -> beta ~0.83
a1 = 100 * 300 / 1800  # = 16.67 erlangs
print(f"Square-root staffing: A={a1:.2f}, N=21 => beta=(N-A)/sqrt(A)={(21-a1)/math.sqrt(a1):.2f}")

# Chat concurrency: effective AHT = AHT/concurrency; shows Erlang C applied to scaled load is only an approximation
print("Chat concurrency factor table (callcentrehelper blog): EAHT = AHT / factor; 600s / 2.5 = %.0fs" % (600 / 2.5))
# Shrinkage gross-up: 80 productive hours at 30% shrinkage -> 114.3 scheduled hours (NICE glossary example)
print("Shrinkage gross-up 80/(1-0.30) = %.1f h" % (80 / 0.70))
print("OVERALL:", "ALL PASS" if ok else "FAILURES")
raise SystemExit(0 if ok else 1)
