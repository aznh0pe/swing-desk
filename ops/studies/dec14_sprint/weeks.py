import sys, json; sys.path.insert(0, __file__.rsplit('/', 1)[0])
from h import *
sp = json.load(open('/home/claude/work/sprint/specs/s2.json'))[0]; sp['params'] = {"rs": 0.8, "b": 0.09, "t": 2}; sp.pop('grid', None)
t = trades(sp); a, b = two(t); print(fmt(a, b))
d = DAYS.copy(); d['new'] = t.groupby('signal_date').size().reindex(d.index).fillna(0)
d['week'] = d.index.to_period('W-FRI')
for lab, m in (('2008-2021', d[d.index < SPLIT]), ('2022-now', d[d.index >= SPLIT])):
    w = m.groupby('week').agg(a=('aplus_n', 'sum'), n=('new', 'sum'), days_new=('new', lambda x: (x > 0).sum()))
    print(lab, 'weeks', len(w), '| zero A+ before', int((w.a == 0).sum()), 'after', int(((w.a + w.n) == 0).sum()), '| under 5 A+ before', int((w.a < 5).sum()), 'after', int(((w.a + w.n) < 5).sum()),
          '| signal days', int((m.new > 0).sum()), 'of which no A+ that day', int(((m.new > 0) & ~m.has).sum()), '| setups on those days', int(m.new[(m.new > 0) & ~m.has].sum()))
q = t[~t.has.fillna(False)]; c, e = two(q); print('on days with no other A+ setup:', fmt(c, e))
yr = t[t.filled].assign(y=lambda x: x.signal_date.dt.year).groupby('y').agg(n=('ret', 'size'), days=('signal_date', 'nunique'), win=('ret', lambda x: round((x > 0).mean(), 3)), avg=('ret', lambda x: round(100 * x.mean(), 2)))
print(yr.T.to_string())
f = t[t.filled & t.ret.notna()]
for lab, g in (('2008-2021', f[f.signal_date < SPLIT]), ('2022-now', f[f.signal_date >= SPLIT])):
    print(lab, 'avg win %.2f%% avg loss %.2f%% worst %.1f%% | exits' % (100 * g.ret[g.ret > 0].mean(), 100 * g.ret[g.ret <= 0].mean(), 100 * g.ret.min()), g.reason.value_counts(normalize=True).round(3).to_dict(), '| avg hold', round(g.held.mean(), 1), '| losses worse than -8%:', int((g.ret < -0.08).sum()), 'of', len(g))
print('last signals:', t.signal_date.max().date(), '| 2026 signal days', t[t.signal_date >= '2026-01-01'].signal_date.nunique())
