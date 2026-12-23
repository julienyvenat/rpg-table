import {build} from 'esbuild';
import {copyFile,mkdir} from 'node:fs/promises';
await build({entryPoints:['src/main.tsx'],bundle:true,external:['/static/*'],minify:true,format:'esm',target:'es2022',outfile:'../rpg_table/static/play/app.js',legalComments:'linked',define:{'process.env.NODE_ENV':'"production"'},
  loader:{'.woff2':'file'},assetNames:'fonts/[name]'});
// Combat visual effects (CDC Effets visuels, lot 2): PixiJS in its own bundle, loaded by the screens that show an effect.
await build({entryPoints:['src/effects/engine.ts'],bundle:true,minify:true,format:'esm',target:'es2022',outfile:'../rpg_table/static/play/effects.js',legalComments:'linked'});
await copyFile('node_modules/pixi.js/LICENSE','../rpg_table/static/play/pixi.LICENSE.txt');
await copyFile('node_modules/react/LICENSE','../rpg_table/static/play/react.LICENSE.txt');
await copyFile('node_modules/react-dom/LICENSE','../rpg_table/static/play/react-dom.LICENSE.txt');
await copyFile('node_modules/html-to-image/LICENSE','../rpg_table/static/play/html-to-image.LICENSE.txt');
// Charte (lot 0 DA): the self-hosted fonts ship with their SIL OFL 1.1 licence.
await mkdir('../rpg_table/static/play/fonts',{recursive:true});
for(const family of ['Cinzel','Spectral','Geist'])await copyFile(`src/fonts/OFL-${family}.txt`,`../rpg_table/static/play/fonts/OFL-${family}.txt`);
