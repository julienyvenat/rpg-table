import {build} from 'esbuild';
import {copyFile} from 'node:fs/promises';
await build({entryPoints:['src/main.tsx'],bundle:true,external:['/static/*'],minify:true,format:'esm',target:'es2022',outfile:'../rpg_table/static/play/app.js',legalComments:'linked',define:{'process.env.NODE_ENV':'"production"'}});
await copyFile('node_modules/react/LICENSE','../rpg_table/static/play/react.LICENSE.txt');
await copyFile('node_modules/react-dom/LICENSE','../rpg_table/static/play/react-dom.LICENSE.txt');
