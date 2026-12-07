from services import code_runner as cr

print("=" * 55)
print("  COGNIQ – Full Compiler Test Suite")
print("=" * 55)

tests = {
    "Python 3": ("python", "n = int(input()); print(n * n)", [{"input": "7", "expected_output": "49"}]),
    "JavaScript": ("javascript",
        "const lines = require('fs').readFileSync(0,'utf8').split('\\n'); console.log(parseInt(lines[0]) * parseInt(lines[1]));",
        [{"input": "6\n7", "expected_output": "42"}]
    ),
    "C (gcc)": ("c",
        '#include <stdio.h>\nint main() { int n; scanf("%d",&n); printf("%d\\n",n*n); return 0; }',
        [{"input": "9", "expected_output": "81"}]
    ),
    "C++ (g++)": ("cpp",
        '#include <bits/stdc++.h>\nusing namespace std;\nint main() { int n; cin>>n; cout<<n*n<<endl; return 0; }',
        [{"input": "11", "expected_output": "121"}]
    ),
    "Java": ("java",
        'import java.util.*;\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        int n = sc.nextInt();\n        System.out.println(n * n);\n    }\n}',
        [{"input": "12", "expected_output": "144"}]
    ),
}

all_pass = True
for name, (lang, code, cases) in tests.items():
    r = cr.run_against_tests(code, lang, cases)
    ok = r["passed"] == r["total"]
    all_pass = all_pass and ok
    status = "PASS" if ok else "FAIL"
    err = r.get("error") or r.get("compile_error") or ""
    actual = r["results"][0]["actual"] if r.get("results") else ""
    print(f"  [{status}] {name:<20}  passed={r['passed']}/{r['total']}  output={repr(actual)}  {err[:60] if err else ''}")

print()
print("All tests passed!" if all_pass else "Some tests failed!")
