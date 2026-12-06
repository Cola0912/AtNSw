'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {Battle} = require('./vendor/pokemon-showdown');
const {damage} = require('./damage');
const {validate,play,actions} = require('./train');
const example = require('./example.json');

test('physical/special split and Champions-specific content', () => {
  assert.equal(require('./data/gen3.json').moves.shadowball.category,'Physical');
  assert.equal(require('./data/gen4.json').moves.shadowball.category,'Special');
  assert.equal(require('./data/champions.json').species.charizard.nameJa,'リザードン');
  assert.ok(require('./data/champions.json').species.heatranmega);
  assert.ok(damage({...example,defender:{name:'Heatran-Mega'}}).defenderHP > 0);
});

test('Champions calculator agrees with battle engine on every noncritical roll', () => {
  const result=damage(example);
  const b=new Battle({formatid:'gen9championscustomgame',seed:'1,2,3,4'});
  for(const [id,set] of [['p1',example.attacker],['p2',example.defender]]) {
    b.setPlayer(id,{name:id,team:[{...set,species:set.name,moves:['Flamethrower'],level:50}]});
  }
  if(b.requestState==='teampreview') b.makeChoices('team 1','team 1');
  const attacker=b.p1.active[0], defender=b.p2.active[0];
  assert.equal(result.defenderHP,defender.maxhp);
  const rolls=[];
  for(let roll=85;roll<=100;roll++) {
    b.randomizer=base=>Math.floor(base*roll/100);
    const move=b.dex.getActiveMove(example.move);
    move.willCrit=false;
    rolls.push(b.actions.getDamage(attacker,defender,move,true));
  }
  assert.deepEqual(result.damage,rolls);
  b.destroy();
});

test('M-D roster validates and a seeded episode produces identical updates', () => {
  validate();
  const first={}, second={};
  assert.equal(play(42,first,'train'),play(42,second,'train'));
  assert.deepEqual(first,second);
  assert.ok(Object.keys(first).length);
});

test('forced replacement excludes the active slot and fainted reserves', () => {
  const req={forceSwitch:[true],side:{pokemon:[
    {active:true,condition:'0 fnt'}, {condition:'0 fnt'}, {details:'Blastoise, L50',condition:'100/100'},
  ]}};
  assert.deepEqual(actions(req),[['switch 3','switch:Blastoise']]);
});

test('Champions rejects main-series EV spreads', () => {
  assert.throws(()=>damage({...example,attacker:{name:'Charizard',evs:{spa:252}}}),/stat points/);
});
