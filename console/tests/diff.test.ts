import { describe, expect, it } from "vitest";
import { parsePatch } from "../src/lib/diff";

const PATCH = `diff --git a/src/a.py b/src/a.py
index 1111111..2222222 100644
--- a/src/a.py
+++ b/src/a.py
@@ -1,4 +1,4 @@ def main():
 import os
--- removed comment line
+print("hi")

 x = 1
\\ No newline at end of file
diff --git a/NEW.md b/NEW.md
new file mode 100644
index 0000000..3333333
--- /dev/null
+++ b/NEW.md
@@ -0,0 +1,2 @@
+# New
+text
diff --git a/old.txt b/old.txt
deleted file mode 100644
--- a/old.txt
+++ /dev/null
@@ -1 +0,0 @@
-gone
diff --git a/logo.png b/logo.png
new file mode 100644
Binary files /dev/null and b/logo.png differ
diff --git a/x.txt b/y.txt
similarity index 100%
rename from x.txt
rename to y.txt
`;

describe("parsePatch", () => {
  const files = parsePatch(PATCH);

  it("finds every file with its status", () => {
    expect(files.map((f) => [f.path, f.status])).toEqual([
      ["src/a.py", "modified"],
      ["NEW.md", "added"],
      ["old.txt", "deleted"],
      ["logo.png", "binary"],
      ["y.txt", "renamed"],
    ]);
    expect(files[4].oldPath).toBe("x.txt");
  });

  it("numbers lines and counts additions and deletions; a removed line that starts with -- is a deletion", () => {
    const a = files[0];
    expect(a.additions).toBe(1);
    expect(a.deletions).toBe(1);
    expect(a.lines.map((l) => [l.kind, l.text, l.oldNo ?? null, l.newNo ?? null])).toEqual([
      ["hunk", "@@ -1,4 +1,4 @@ def main():", null, null],
      ["ctx", "import os", 1, 1],
      ["del", "-- removed comment line", 2, null],
      ["add", 'print("hi")', null, 2],
      ["ctx", "", 3, 3],
      ["ctx", "x = 1", 4, 4],
      ["meta", "\\ No newline at end of file", null, null],
    ]);
    expect(files[1].lines.filter((l) => l.kind === "add").map((l) => l.newNo)).toEqual([1, 2]);
    expect(files[2].deletions).toBe(1);
  });

  it("returns nothing for an empty patch", () => {
    expect(parsePatch("")).toEqual([]);
  });
});
