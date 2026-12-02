"""Week-1 conversion probe.

Runs latex2mathml over a probe set and reports:
  - which in-scope equations pass every conversion check,
  - the MathML tags actually emitted (this becomes the whitelist),
  - whether the ambiguous notations stay ambiguous after conversion,
  - what out-of-scope input turns into.

The probe set is for testing the converter only. It is not the DEV or TEST set.
Costs zero credits.
"""
import json
from collections import Counter

from conversion import convert, save_whitelist, shape

IN_SCOPE = {
    "fraction": [r"\frac{1}{2}", r"\frac{x^2+1}{2}", r"\frac{a+b}{c-d}",
                 r"\frac{1}{1+\frac{1}{x}}", r"\frac{\alpha}{\beta+\gamma}"],
    "power": [r"x^2", r"x^{n+1}", r"e^{-x^2}", r"2^{3^4}", r"(a+b)^{2n}"],
    "root": [r"\sqrt{x}", r"\sqrt{x+1}", r"\sqrt[3]{x}", r"\sqrt{\frac{a}{b}}",
             r"\sqrt{1+\sqrt{x}}"],
    "subscript": [r"x_i", r"a_{i+1}", r"x_{i_j}", r"x_i^2", r"x^2_i"],
    "brackets": [r"(a+b)(c-d)", r"\left(\frac{a}{b}\right)^{n-1}", r"[a(b+c)]^2",
                 r"((x+1)^2+1)^2", r"\left[\frac{x}{y}\right]"],
    "sum/integral": [r"\sum_{i=1}^{n} a_i", r"\sum_{k=0}^{\infty} \frac{x^k}{k!}",
                     r"\int_0^1 x^2 \, dx", r"\int_{a}^{b} \sin x \, dx",
                     r"\sum_{i=1}^{n} \sum_{j=1}^{m} a_{ij}"],
    "tokens": [r"\sin(\theta) + \cos(\theta)", r"\log(x) - \ln(y)",
               r"\alpha \cdot \beta \times 2.5", r"x \le y \pm \pi"],
}

# The seven flag patterns. They must convert cleanly AND stay flat/ambiguous.
FLAG_PATTERNS = [
    (r"\sin x^2", "power of the argument or of the function"),
    (r"f^{-1}(x)", "inverse or reciprocal"),
    (r"a/bc", "slash followed by juxtaposition"),
    (r"f(x+1)", "function application or multiplication"),
    (r"\sin ab", "function argument longer than one term"),
    (r"\sum_{i=1}^n a_i + b", "does the sum's body include '+ b'"),
    (r"2\frac{1}{2}", "mixed number or product"),
]

OUT_OF_SCOPE = [r"\begin{matrix}a&b\\c&d\end{matrix}", r"\text{if } x", r"x'",
                r"\foo{x}", r"\frac{1}{", r"\lim_{x \to 0} x", r"\vec{v}",
                r"\binom{n}{k}", ""]


def main():
    report = {"in_scope": [], "flags": [], "out_of_scope": []}
    tag_counts = Counter()

    print("IN-SCOPE EQUATIONS")
    passed = total = 0
    for construct, equations in IN_SCOPE.items():
        for latex in equations:
            result = convert(latex)
            total += 1
            passed += result.status == "OK"
            if result.status == "OK":
                tag_counts.update(result.tags)
            print(f"  {result.status:<18} {construct:<13} {latex}")
            if result.status != "OK":
                print(f"      -> {result.message}")
            report["in_scope"].append({"construct": construct, "latex": latex,
                                       "status": result.status, "message": result.message,
                                       "shape": shape(result.root) if result.root is not None else None})
    print(f"  {passed} of {total} pass every check\n")

    print("TAGS EMITTED ON PASSING IN-SCOPE EQUATIONS (the whitelist)")
    for tag, count in sorted(tag_counts.items()):
        print(f"  {tag:<12} {count}")
    save_whitelist(tag_counts)
    print("  saved to mathml_whitelist.json\n")

    print("FLAG PATTERNS (should convert, and the tree should not pick a meaning)")
    for latex, why in FLAG_PATTERNS:
        result = convert(latex, whitelist=tag_counts)
        tree = shape(result.root) if result.root is not None else "-"
        print(f"  {result.status:<18} {latex:<22} {why}")
        print(f"      {tree}")
        report["flags"].append({"latex": latex, "why": why, "status": result.status,
                                "message": result.message, "shape": tree})
    print()

    print("OUT-OF-SCOPE INPUT (should never be OK)")
    for latex in OUT_OF_SCOPE:
        result = convert(latex, whitelist=tag_counts)
        print(f"  {result.status:<18} {latex!r}")
        print(f"      -> {result.message}")
        report["out_of_scope"].append({"latex": latex, "status": result.status,
                                       "message": result.message})

    with open("probe_report.json", "w") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print("\nfull report saved to probe_report.json")


if __name__ == "__main__":
    main()
