import { createProgram } from "./cli.js";
import { printError } from "./lib/output.js";

process.on("unhandledRejection", (err) => {
  printError(err instanceof Error ? err.message : String(err));
  process.exit(1);
});

createProgram()
  .parseAsync()
  .catch((err) => {
    printError(err instanceof Error ? err.message : String(err));
    process.exit(1);
  });
