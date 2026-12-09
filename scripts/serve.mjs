// `npm run serve` entry: serves the generated public site/ on 127.0.0.1.
// The server implementation and CLI live in scripts/lib/serve.mjs.
import { createStaticServer } from './lib/serve.mjs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const siteRoot = join(here, '..', 'site');
const port = Number(process.env.PORT ?? process.argv[2] ?? 8123);

const staticServer = createStaticServer(siteRoot);
const { port: actualPort } = await staticServer.listen(port, '127.0.0.1');
console.log(`proof public site serving ${siteRoot}`);
console.log(`open http://127.0.0.1:${actualPort}/  (Ctrl+C to stop)`);

const shutdown = async () => {
  await staticServer.close();
  process.exit(0);
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
