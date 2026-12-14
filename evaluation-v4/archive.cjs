// Opt-in, local, synthetic runs only. Preserve four work files, never a whole workspace.
const fs = require("node:fs")
const path = require("node:path")

function archive(work, dest) {
  fs.mkdirSync(dest, { mode: 0o700 })
  if (fs.realpathSync(work) !== path.resolve(work)) throw Error("Non-canonical workspace")
  const report = {}
  for (const name of ["task.json", "records.json", "validated.json", "result.json"]) {
    const file = path.join(work, name)
    try {
      const stat = fs.lstatSync(file)
      if (!stat.isFile() || stat.nlink !== 1 || fs.realpathSync(file) !== file) {
        report[name] = "unsafe"
        continue
      }
      if (stat.size > 2 * 1024 * 1024) {
        report[name] = "oversize"
        continue
      }
      const bytes = fs.readFileSync(file)
      const obj = JSON.parse(bytes.toString("utf8").replace(/^\uFEFF/, ""))
      if (!obj || typeof obj !== "object") throw Error("invalid")
      fs.writeFileSync(path.join(dest, name), bytes, { mode: 0o600, flag: "wx" })
      report[name] = "saved"
    } catch (err) {
      report[name] = err.code === "ENOENT" ? "missing" : "invalid"
    }
  }
  return report
}
module.exports = { archive }
