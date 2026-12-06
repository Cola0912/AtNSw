'use strict';
const fs = require('node:fs');
const calc = require('./build/calc.cjs');
function damage(input) {
  const gen = input.format === 'champions' ? 0 : Number(/^gen([3-9])$/.exec(input.format)?.[1]);
  if (!Number.isInteger(gen)) throw Error('Expected champions or gen3 through gen9');
  const dex = calc.Generations.get(gen);
  function pokemon(set) {
    if (gen === 0) {
      const points = Object.entries(set.evs || {});
      if (points.some(([stat, value]) => !['hp','atk','def','spa','spd','spe'].includes(stat) ||
          !Number.isInteger(value) || value < 0 || value > 32) ||
          points.reduce((sum, [,value]) => sum + value, 0) > 66) throw Error('Invalid Champions stat points');
      if (set.level !== undefined && set.level !== 50) throw Error('Champions uses level 50');
    }
    if (!dex.species.get(calc.toID(set.name))) throw Error('Species missing from calculator: ' + set.name);
    for (const [key, table] of [['ability',dex.abilities],['item',dex.items],['nature',dex.natures]]) {
      if (set[key] && !table.get(calc.toID(set[key]))) throw Error('Unknown ' + key + ': ' + set[key]);
    }
    return new calc.Pokemon(dex, set.name, set);
  }
  if (!dex.moves.get(calc.toID(input.move))) throw Error('Unknown move: ' + input.move);
  const attacker = pokemon(input.attacker), defender = pokemon(input.defender);
  const result = calc.calculate(dex, attacker, defender, new calc.Move(dex,input.move,input.moveOptions), new calc.Field(input.field));
  return {range:result.range(), damage:result.damage, defenderHP:defender.maxHP(), description:result.desc()};
}
if (require.main === module) console.log(JSON.stringify(damage(JSON.parse(fs.readFileSync(process.argv[2],'utf8').replace(/^\uFEFF/,''))),null,2));
module.exports = {damage};

