'use strict';
const path = require('node:path');
const esbuild = require('./vendor/pokemon-showdown/node_modules/esbuild');
esbuild.buildSync({
  entryPoints:[path.join(__dirname,'vendor/damage-calc/calc/src/index.ts')],
  outfile:path.join(__dirname,'build/calc.cjs'),
  bundle:true, platform:'node', format:'cjs',
});
