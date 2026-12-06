'use strict';
const fs = require('node:fs');
const {Battle, TeamValidator} = require('./vendor/pokemon-showdown');
const formatid = 'gen9championsbssregmd';
const roster = [
  ['Charizard','Blaze','Charizardite Y','Flamethrower','Air Slash','Dragon Pulse','Solar Beam'],
  ['Blastoise','Torrent','Sitrus Berry','Surf','Ice Beam','Dark Pulse','Aqua Jet'],
  ['Venusaur','Overgrow','Leftovers','Giga Drain','Sludge Bomb','Earth Power','Sleep Powder'],
  ['Garchomp','Rough Skin','Yache Berry','Earthquake','Dragon Claw','Rock Slide','Swords Dance'],
  ['Gardevoir','Trace','Choice Scarf','Psychic','Moonblast','Shadow Ball','Thunderbolt'],
  ['Lucario','Inner Focus','Focus Sash','Close Combat','Bullet Punch','Earthquake','Swords Dance'],
];
const team = roster.map(([species,ability,item,...moves]) => {
  const physical = ['Lucario','Garchomp'].includes(species);
  return {name:species,species,ability,item,moves,level:50,nature:physical?'Jolly':'Timid',
    evs:{hp:2,[physical?'atk':'spa']:32,spe:32}};
});
function validate(roster = team) {
  const errors = new TeamValidator(formatid).validateTeam(structuredClone(roster));
  if (errors) throw Error(errors.join('\n'));
}
function rng(seed) {
  let value = seed >>> 0;
  return () => {
    value = (Math.imul(value,1664525) + 1013904223) >>> 0;
    return value / 4294967296;
  };
}
function shuffled(values,random) {
  const out = values.slice();
  for (let i=out.length-1;i>0;i--) {
    const j=Math.floor(random()*(i+1));
    [out[i],out[j]]=[out[j],out[i]];
  }
  return out;
}
function actions(req) {
  const options = [];
  const active = req.active?.[0];
  for (const [i,m] of (active?.moves || []).entries()) {
    if (m.disabled || m.pp === 0) continue;
    options.push(['move '+(i+1), m.id]);
    if (active.canMegaEvo) options.push(['move '+(i+1)+' mega',m.id+'+mega']);
  }
  if (!active?.trapped) {
    req.side.pokemon.forEach((p,i) => {
      if (!p.active && !p.condition.endsWith(' fnt')) options.push(['switch '+(i+1),'switch:'+p.details.split(',')[0]]);
    });
  }
  return options;
}
function play(seed, table, mode, config = {}) {
  const setup=rng(seed), player=rng(seed ^ 0x9e3779b9), enemy=rng(seed ^ 0xb107faba);
  const battle=new Battle({formatid,seed:Array.from({length:4},()=>Math.floor(setup()*65536)).join(',')});
  const visited=new Map();
  for (const id of ['p1','p2']) battle.setPlayer(id,{name:id,team:structuredClone(shuffled((id === "p1" ? config.team : config.opponent) ?? team,setup))});
  while (!battle.ended) {
    const decisions=[];
    for (const side of battle.sides) {
      const req=side.activeRequest;
      if (!req || req.wait) continue;
      if (req.teamPreview) {
        // Each roster was independently shuffled, so this samples an ordered three uniformly.
        const order = config.preview?.[side.id];
        const slots = order ? order.map(name=>side.pokemon.findIndex(p=>p.species.name===name)+1) : [1,2,3];
        if (slots.length!==3 || new Set(slots).size!==3 || slots.includes(0)) throw Error('Invalid preview selection');
        decisions.push([side.id,'team '+slots.join('')]);
        continue;
      }
      const random=side.id==='p1'?player:enemy;
      const options=shuffled(actions(req),random);
      if (!options.length) throw Error('No legal action');
      let chosen=options[0];
      const prior = config.score && (side.id==='p1' || config.smartEnemy)
        ? new Map(options.map(option=>[option[1], config.score(battle, side, option)])) : new Map();
      if (side.id==='p2' && config.smartEnemy && random()>0.12) {
        for(const option of options) if(prior.get(option[1])>prior.get(chosen[1])) chosen=option;
      }
      if (side.id==='p1' && mode!=='random') {
        const own=side.active[0], foe=side.foe.active[0];
        // Only the two visible species and our own faint status enter the policy.
        const state=[own.species.id,foe.species.id,req.forceSwitch?'replace':'act'].join('/');
        const values=table[state] || {};
        if (mode==='eval' || random()>0.22) {
          const score = key => (values[key]?.q ?? 0) + (prior.get(key) ?? 0);
          for (const option of options) {
            if (score(option[1]) > score(chosen[1])) chosen=option;
          }
        }
        if(mode==='train') visited.set(state+'|'+chosen[1],[state,chosen[1]]);
      }
      decisions.push([side.id,chosen[0]]);
    }
    if (!decisions.length) throw Error('Battle stalled');
    for (const [id,cmd] of decisions) {
      if(!battle.choose(id,cmd)) throw Error(cmd+' '+battle.getSide(id).choice.error);
    }
  }
  const reward=battle.winner==='p1'?1:battle.winner==='p2'?-1:0;
  if(mode==='train') for(const [state,key] of visited.values()) {
    const values=table[state] ||= {};
    const entry=values[key] ||= {q:0,n:0};
    entry.q+=(reward-entry.q)/++entry.n;
  }
  battle.destroy();
  return reward;
}
function evaluate(table,n) {
  const results={};
  for(const mode of ['random','eval']) {
    const tally={wins:0,losses:0,draws:0};
    for(let i=0;i<n;i++) {
      const r=play(100000000+i,table,mode);
      tally[r===1?'wins':r===-1?'losses':'draws']++;
    }
    results[mode]=tally;
  }
  return results;
}
if(require.main===module) {
  validate();
  const [command='train',count='2000',evalCount='300']=process.argv.slice(2);
  const n=Number(count), m=Number(evalCount);
  if(![n,m].every(x=>Number.isSafeInteger(x)&&x>0&&x<100000000)) throw Error('Invalid episode count');
  if(command==='eval') console.log(evaluate(JSON.parse(fs.readFileSync('policy.json')).table,n));
  else if(command==='train') {
    const table={};
    for(let i=0;i<n;i++) play(i+1,table,'train');
    const report={formatid,episodes:n,trainingSeedStart:1,evaluationSeedStart:100000000,
      evaluationEpisodes:m,states:Object.keys(table).length,results:evaluate(table,m)};
    fs.writeFileSync('policy.json',JSON.stringify({formatid,table}));
    fs.writeFileSync('evaluation.json',JSON.stringify(report,null,2));
    console.log(report);
  } else throw Error('Expected train or eval');
}
module.exports={validate,play,evaluate,actions,team};

