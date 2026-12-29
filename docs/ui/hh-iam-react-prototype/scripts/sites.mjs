import { readFile, writeFile } from 'node:fs/promises'
const sites = JSON.parse(await readFile(new URL('../src/config/sites.json', import.meta.url), 'utf8'))
const index = await readFile(new URL('../dist/index.html', import.meta.url), 'utf8')
for (const [id, site] of Object.entries(sites)) {
  const entry = index
    .replace(/<title>.*?<\/title>/, '<title>' + site.title + ' · 交互原型</title>')
    .replace('<head>', '<head>\n<meta name="hh-site" content="' + id + '">')
  await writeFile(new URL('../dist/' + id + '.html', import.meta.url), entry)
}
