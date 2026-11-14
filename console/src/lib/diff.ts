/** Parse a git patch (unified diff) into files and lines, for the coloured diff view. */

export type DiffLineKind = "add" | "del" | "ctx" | "hunk" | "meta";

export interface DiffLine {
  kind: DiffLineKind;
  text: string;
  oldNo?: number;
  newNo?: number;
}

export interface DiffFile {
  oldPath: string;
  newPath: string;
  /** The path to show: the new path, or the old one for a deleted file. */
  path: string;
  status: "added" | "deleted" | "renamed" | "modified" | "binary";
  additions: number;
  deletions: number;
  lines: DiffLine[];
}

const HUNK = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/;

function stripPrefix(p: string): string {
  const unquoted = p.replace(/^"(.*)"$/, "$1").replace(/\t.*$/, "");
  return unquoted === "/dev/null" ? unquoted : unquoted.replace(/^[ab]\//, "");
}

export function parsePatch(patch: string): DiffFile[] {
  const files: DiffFile[] = [];
  let file: DiffFile | undefined;
  let oldNo = 0;
  let newNo = 0;
  let inHunk = false;
  const lines = patch.replace(/\r\n/g, "\n").split("\n");
  if (lines.length && lines[lines.length - 1] === "") lines.pop();

  for (const line of lines) {
    if (line.startsWith("diff --git ")) {
      const m = /^diff --git "?a\/(.+?)"? "?b\/(.+?)"?$/.exec(line);
      const a = m?.[1] ?? line.slice(11);
      const b = m?.[2] ?? a;
      file = { oldPath: a, newPath: b, path: b, status: "modified", additions: 0, deletions: 0, lines: [] };
      files.push(file);
      inHunk = false;
      continue;
    }
    if (!file) continue;

    const hunk = HUNK.exec(line);
    if (hunk) {
      oldNo = Number(hunk[1]);
      newNo = Number(hunk[2]);
      inHunk = true;
      file.lines.push({ kind: "hunk", text: line });
      continue;
    }

    if (inHunk) {
      const mark = line[0];
      if (mark === "+") {
        file.lines.push({ kind: "add", text: line.slice(1), newNo: newNo++ });
        file.additions++;
      } else if (mark === "-") {
        file.lines.push({ kind: "del", text: line.slice(1), oldNo: oldNo++ });
        file.deletions++;
      } else if (mark === "\\") {
        file.lines.push({ kind: "meta", text: line });
      } else {
        file.lines.push({ kind: "ctx", text: line.slice(1), oldNo: oldNo++, newNo: newNo++ });
      }
      continue;
    }

    // The header lines of one file, before its first hunk.
    if (line.startsWith("new file mode")) file.status = "added";
    else if (line.startsWith("deleted file mode")) file.status = "deleted";
    else if (line.startsWith("rename from ")) {
      file.status = "renamed";
      file.oldPath = line.slice("rename from ".length);
    } else if (line.startsWith("rename to ")) {
      file.status = "renamed";
      file.newPath = file.path = line.slice("rename to ".length);
    } else if (line.startsWith("Binary files ") || line === "GIT binary patch") {
      file.status = "binary";
      file.lines.push({ kind: "meta", text: line });
    } else if (line.startsWith("--- ")) {
      file.oldPath = stripPrefix(line.slice(4));
    } else if (line.startsWith("+++ ")) {
      const p = stripPrefix(line.slice(4));
      if (p === "/dev/null") file.path = file.oldPath;
      else file.newPath = file.path = p;
    }
  }
  return files;
}
