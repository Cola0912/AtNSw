'use strict';
const fs = require('node:fs');
const {Dex} = require('./vendor/pokemon-showdown');
const formats = ['gen3','gen4','gen5','gen6','gen7','gen8','gen9','champions'];
function catalogue(format) {
  if (!formats.includes(format)) throw Error('Unknown generation: ' + format);
  const dex = Dex.mod(format);
  const included = row => row.exists && row.gen <= dex.gen && !row.isNonstandard;
  const text = dex.loadTextData('ja');
  function rows(table, labels, fields) {
    return Object.fromEntries(table.all().filter(included).map(row => [
      row.id, {...Object.fromEntries(fields.map(field => [field, row[field]])),
        nameJa: labels?.[row.id]?.name, shortDesc: labels?.[row.id]?.shortDesc},
    ]));
  }
  const data = {
    format,
    species: rows(dex.species, text.Pokedex, ['name','num','types','baseStats','abilities','weightkg']),
    moves: rows(dex.moves, text.Moves, ['name','type','category','basePower','accuracy','pp','priority','target','shortDesc']),
    abilities: rows(dex.abilities, text.Abilities, ['name','shortDesc']),
    items: rows(dex.items, text.Items, ['name','shortDesc']),
    types: rows(dex.types, null, ['name','damageTaken']),
  };
  for (const [id, species] of Object.entries(data.species)) {
    species.movePool = [...dex.species.getMovePool(id)].filter(move => data.moves[move]).sort();
  }
  return data;
}
if (require.main === module) {
  fs.mkdirSync('data', {recursive:true});
  for (const format of formats) {
    const data = catalogue(format);
    fs.writeFileSync('data/' + format + '.json', JSON.stringify(data));
    console.log(format, Object.keys(data.species).length, 'species/forms');
  }
}
module.exports = {catalogue};
