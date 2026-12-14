#!/usr/bin/env python3
"""Count how many times a kernel acquires each of its windows per launch.

A core tile's DMA channel runs a ping-pong BD chain that never stops on its
own, so the number of blocks it carries in one launch is set by the kernel:
every ``acquire_input_window(w)`` / ``acquire_output_window(w)`` hands one
block of ``w`` to or from the DMA.  The compiler resolves every tiling
parameter to an ``const int`` literal before the kernel is built, so the
count is a static product of the constant trip counts of the loops around
each acquire.

This is a small structural scanner, not a C++ front end.  It understands
``const int`` declarations, counted ``for`` loops with a constant bound,
blocks, and plain statements.  Anything it cannot bound (``while``, a
non-constant trip count, an acquire under an ``if`` whose condition is not a
constant) makes that window's count ``None`` so the caller can skip it
instead of reporting a wrong number.
"""

import re

RE_CONST = re.compile(r'\bconst\s+(?:int|unsigned|int32_t|uint32_t|size_t)\s+'
                      r'(\w+)\s*=\s*([^;]+);')
RE_ACQ = re.compile(r'\bacquire_(input|output)_window\s*\(\s*(\w+)\s*\)')
RE_FOR = re.compile(
    r'\(\s*(?:int|unsigned|size_t|int32_t)?\s*(\w+)\s*=\s*([^;]+);'
    r'\s*\1\s*(<=|<|!=)\s*([^;]+);\s*'
    r'(?:\1\s*\+\+|\+\+\s*\1|\1\s*\+=\s*([^)]+))\s*\)\s*$')


RE_DEFINE = re.compile(r'^\s*#\s*define\s+(\w+)(?:\s+(.*))?$')


def _defines(text):
    """Object-like #define NAME VALUE pairs (function-like macros skipped)."""
    out = {}
    for line in text.splitlines():
        m = RE_DEFINE.match(line)
        if m and '(' not in m.group(1):
            out[m.group(1)] = (m.group(2) or '1').strip()
    return out


def _preprocess(text, defines):
    """Drop inactive #if/#ifdef/#ifndef branches and every directive line.

    ``defines`` maps macro names to their replacement text; a directive whose
    condition cannot be evaluated keeps its first branch (the conservative
    choice is irrelevant for counting: unknown code is still scanned).
    """
    env = {}
    for k, v in defines.items():
        iv = _eval(v, env)
        env[k] = iv if iv is not None else 1
    keep, stack, out = True, [], []
    for line in text.splitlines():
        d = re.match(r'\s*#\s*(\w+)\s*(.*)', line)
        if not d:
            out.append(line if keep else '')
            continue
        word, arg = d.group(1), d.group(2).strip()
        if word in ('if', 'ifdef', 'ifndef'):
            if word == 'ifdef':
                cond = arg in defines
            elif word == 'ifndef':
                cond = arg not in defines
            else:
                expr = re.sub(r'defined\s*\(?\s*(\w+)\s*\)?',
                              lambda m: '1' if m.group(1) in defines else '0', arg)
                v = _eval(expr, {**{k: 0 for k in re.findall(r'[A-Za-z_]\w*', expr)}, **env})
                cond = True if v is None else bool(v)
            stack.append((keep, cond))
            keep = keep and cond
        elif word == 'else' and stack:
            outer, cond = stack[-1]
            keep = outer and not cond
        elif word == 'endif' and stack:
            keep = stack.pop()[0]
        out.append('')
    return '\n'.join(out)


def _strip(src):
    src = re.sub(r'/\*.*?\*/', ' ', src, flags=re.S)
    return re.sub(r'//[^\n]*', ' ', src)


def _eval(expr, env):
    expr = expr.strip()
    if not re.fullmatch(r'[\w\s+\-*/%()<>=!&|]+', expr):
        return None
    py = re.sub(r'(?<![/])/(?![/])', '//', expr)
    py = py.replace('&&', ' and ').replace('||', ' or ')
    py = re.sub(r'!(?!=)', ' not ', py)
    try:
        v = eval(py, {'__builtins__': {}}, dict(env))
    except Exception:
        return None
    return int(v) if isinstance(v, (int, bool)) else None


def _constants(body):
    env = {}
    for name, expr in RE_CONST.findall(body):
        v = _eval(expr, env)
        if v is not None:
            env[name] = v
    return env


def _match_paren(s, i):
    depth = 0
    for j in range(i, len(s)):
        if s[j] == '(':
            depth += 1
        elif s[j] == ')':
            depth -= 1
            if depth == 0:
                return j
    return -1


def _match_brace(s, i):
    depth = 0
    for j in range(i, len(s)):
        if s[j] == '{':
            depth += 1
        elif s[j] == '}':
            depth -= 1
            if depth == 0:
                return j
    return -1


def _trips(header, env):
    m = RE_FOR.match(header)
    if not m:
        return None
    _, lo, op, hi, step = m.groups()
    lo, hi = _eval(lo, env), _eval(hi, env)
    step = _eval(step, env) if step else 1
    if lo is None or hi is None or not step or step < 0:
        return None
    if op == '<=':
        hi += 1
    return max(0, (hi - lo + step - 1) // step)


class _Counter:
    def __init__(self, env):
        self.env = env
        self.counts = {}
        self.unbounded = set()

    def _hit(self, s, mult):
        for _, win in RE_ACQ.findall(s):
            if mult is None:
                self.unbounded.add(win)
            else:
                self.counts[win] = self.counts.get(win, 0) + mult

    def stmt(self, s, i, mult):
        """Consume one statement starting at s[i]; return the index after it."""
        while i < len(s) and s[i].isspace():
            i += 1
        if i >= len(s):
            return i
        if s[i] == '{':
            end = _match_brace(s, i)
            self.block(s[i + 1:end], mult)
            return end + 1
        kw = re.match(r'(for|while|if|do)\b', s[i:])
        if kw:
            word = kw.group(1)
            j = i + len(word)
            if word == 'do':
                j = self.stmt(s, j, None)
                k = s.find(';', j)
                return k + 1
            p0 = s.find('(', j)
            p1 = _match_paren(s, p0)
            header = s[p0:p1 + 1]
            if word == 'for':
                t = _trips(header, self.env)
                inner = None if (mult is None or t is None) else mult * t
                return self.stmt(s, p1 + 1, inner)
            if word == 'while':
                return self.stmt(s, p1 + 1, None)
            cond = _eval(header[1:-1], self.env)
            if mult == 0:
                then_m = else_m = 0
            elif mult is None or cond is None:
                then_m = else_m = None
            else:
                then_m, else_m = (mult, 0) if cond else (0, mult)
            j = self.stmt(s, p1 + 1, then_m)
            m = re.match(r'\s*else\b', s[j:])
            if m:
                j = self.stmt(s, j + m.end(), else_m)
            return j
        k = i
        depth = 0
        while k < len(s):
            c = s[k]
            if c in '([':
                depth += 1
            elif c in ')]':
                depth -= 1
            elif c == '{' and depth == 0:
                end = _match_brace(s, k)
                k = end
            elif c == ';' and depth == 0:
                break
            k += 1
        self._hit(s[i:k], mult)
        return k + 1

    def block(self, s, mult):
        i = 0
        while i < len(s):
            i = self.stmt(s, i, mult)


def count_window_acquires(func_src, params=None, defines=None):
    """{param: blocks per launch or None} for one kernel function's source.

    ``func_src`` is the function definition including its signature;
    ``params`` limits the result to those names (all acquired names
    otherwise).  A count of 0 means the window is never acquired.
    """
    src = _strip(_preprocess(func_src, defines or {}))
    b = src.find('{')
    if b < 0:
        return {}
    body = src[b + 1:_match_brace(src, b)]
    c = _Counter(_constants(body))
    c.block(body, 1)
    names = params if params is not None else sorted(set(c.counts) | c.unbounded)
    return {n: (None if n in c.unbounded else c.counts.get(n, 0)) for n in names}


def kernel_window_fires(kernel_view):
    """Blocks per launch for each window of a parsed kernel.cc.

    ``kernel_view`` is :func:`aiedbg.debugui.schedule_view.parse_kernel`'s
    result.  Returns ``{window_name: {'param', 'dir', 'fires', 'acq_lock',
    'rel_lock', 'buf_bytes'}}``; ``fires`` is None when the loops around an
    acquire could not be bounded.
    """
    if not kernel_view or not kernel_view.get('source'):
        return {}
    src = kernel_view['source']
    func = '\n'.join(l['code'] for l in src.get('lines', []))
    params = [p['name'] for p in src.get('params', [])]
    text = '\n'.join(l['code'] for l in kernel_view.get('kernel_lines', []))
    path = src.get('path')
    if path:
        try:
            with open(path) as f:
                text += '\n' + f.read()
        except OSError:
            pass
    counts = count_window_acquires(func, params, _defines(text))
    out = {}
    args = [a for a in kernel_view.get('args', [])
            if not a['window'].startswith('window_')]
    wins = {w['name']: w for w in kernel_view.get('windows', [])}
    for a in args:
        if a['arg'] >= len(params):
            continue
        w = wins.get(a['window'], {})
        p = params[a['arg']]
        out[a['window']] = {
            'param': p, 'dir': a['dir'], 'fires': counts.get(p),
            'acq_lock': w.get('acq_lock'), 'rel_lock': w.get('rel_lock'),
            'buf_bytes': w.get('buf_size'),
        }
    return out
