from desensitizer import desensitize, verify_output, DesensitizeError
from desensitizer.lexer import tokenize

cases = [
    # 1. basic
    ('let token = "s3cr3t" in f(token + 1)',
     ["token"], ["s3cr3t"]),
    # 2. shadowing, same name twice
    ("let x = 1 in let x = x + 1 in x", ["x"], []),
    # 3. diamond: a in both branches, b/c disjoint
    ("let a = 1 in (fun b -> b(a))(0) + (fun c -> c(a))(0)",
     ["a", "b", "c"], []),
    # 4. sequential params (no overlap)
    ("(fun f -> f(1))(fun g -> g(2))", ["f", "g"], []),
    # 5. public identifier called PLACEHOLDER
    ("let PLACEHOLDER = 1 in let secret = 2 in PLACEHOLDER + secret",
     ["secret"], []),
    # 6. escaped quotes secret
    (r'let p = "tok=\"abc\"" in p', ["p"], ['tok="abc"']),
    # 7. curried calls and interleaving
    ('let api_key = "k-1234" in let host = "h" in '
     'fun req -> call(host)(api_key + req) + '
     '(fun api_key -> call(api_key)(req))("rotated")',
     ["api_key", "req"], ["k-1234", "rotated"]),
]

for i, (src, names, lits) in enumerate(cases, 1):
    r = desensitize(src, restricted_names=names, restricted_literals=lits)
    print(f"--- case {i} ---")
    print("in :", src)
    print("out:", r.text)
    print("name placeholders:", r.name_placeholders,
          "| literal placeholders:", r.literal_placeholders)
    print("min name count:", r.min_name_placeholders,
          "| min total:", r.min_total_placeholders,
          "| edges:", r.interference_edges)
    print("report:", r.verify_report)
    # explicit re-verify through the public verifier as well
    verify_output(src, r.text, restricted_names=names,
                  restricted_literals=lits)
    out_idents = {t.text for t in tokenize(r.text) if t.kind == "IDENT"}
    out_string_raws = {t.raw for t in tokenize(r.text) if t.kind == "STRING"}
    for s in names:
        assert s not in out_idents, f"LEAK name {s}"
    for s in lits:
        assert s not in out_string_raws, f"LEAK literal {s}"
    print()

# 8. tamper detection
r = desensitize("let a = 1 in a", restricted_names=["a"])
ph = r.name_placeholders["a"]
try:
    verify_output("let a = 1 in a", r.text.replace(ph, "a"),
                  restricted_names=["a"])
    print("TAMPER NOT DETECTED (bad)")
except DesensitizeError as e:
    print("tamper correctly rejected:", e)
