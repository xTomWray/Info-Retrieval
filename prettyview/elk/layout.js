// PrettyView's ELK shim: reads an ELK JSON graph on stdin, writes the laid-out graph on
// stdout. Called by prettyview/layout_elk.py; nothing else in PrettyView needs Node.
const ELK = require("elkjs/lib/elk.bundled.js");
const chunks = [];
process.stdin.on("data", (c) => chunks.push(c));
process.stdin.on("end", () => {
  const graph = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  new ELK()
    .layout(graph)
    .then((out) => process.stdout.write(JSON.stringify(out)))
    .catch((err) => {
      process.stderr.write(String(err && err.stack ? err.stack : err) + "\n");
      process.exit(1);
    });
});
