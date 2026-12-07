from services import code_runner as cr

# Test C with detailed error output
r = cr.run_against_tests(
    '#include <stdio.h>\nint main() { int n; scanf("%d",&n); printf("%d\\n",n*n); return 0; }',
    "c",
    [{"input": "9", "expected_output": "81"}]
)
print("C result:", r)
print("stderr:", r["results"][0]["stderr"] if r.get("results") else "no results")
