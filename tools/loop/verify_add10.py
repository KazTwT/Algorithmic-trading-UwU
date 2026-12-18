import io, re

FILES = ["results/FINAL.md", "results/HANDOFF_CHATGPT.md", "results/REPORT.md"]
BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

for f in FILES:
    s = io.open(f, encoding="utf-8").read()
    ctrl = BAD.findall(s)
    esc = s.count("\\,") + s.count("\\$")
    print(f, "lines", len(s.split("\n")), "ctrl", len(ctrl), "backslash-escapes", esc)

s = io.open("results/FINAL.md", encoding="utf-8").read()
i = s.find("Addendum 10")
print("---- tail of FINAL.md ----")
print(s[i:i + 400])
print("...")
j = s.find("p10 $5,113")
print(s[j - 200:j + 120])
