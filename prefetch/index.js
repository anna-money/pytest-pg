const { spawn } = require("node:child_process");
const { readFileSync } = require("node:fs");

const config = readFileSync("pyproject.toml", "utf8");
const setting = (name) => config.match(new RegExp(`^ *${name} *= *["']?([^"' #\\n]+)`, "m"))?.[1];

const version = setting("pg_version");
if (!version) throw new Error("Set pg_version in pyproject.toml");

const image = `${setting("pg_docker_image_name") ?? "postgres"}:${version}`;
console.log(`Pulling ${image} in the background`);
spawn("docker", ["pull", "-q", image], { detached: true, stdio: "ignore" }).unref();
