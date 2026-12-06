'use strict';
const fs = require('node:fs');
const path = require('node:path');
const {validate, play} = require('../../train');
const formatid = 'gen9championsbssregmd';
const read = file => JSON.parse(fs.readFileSync(path.join(__dirname,file),'utf8'));
const save = (file,obj) => fs.writeFileSync(path.join(__dirname,file),JSON.stringify(obj,null,2));
const id = name => name.toLowerCase().replace(/[^a-z0-9]/g,'');
const prior = {};
let actions = 0, games = 0, skippedTeams = 0;
function observe(replay) {
  if(replay.formatid!==formatid || !/^\|(win\||tie(?:\||$))/m.test(replay.log)) return;
  const lines=replay.log.split('\n');
  // Illusion and Transform can make observed species ambiguous.
  if(lines.some(line=>/^\|poke\|p[12]\|(Zoroark|Zorua|Ditto)\b/.test(line))) { skippedTeams++; return; }
  const active={}, ignored=new Set(), samples=new Map();
  for(const [i,name] of replay.players.entries()) if(/bot/i.test(name)) ignored.add('p'+(i+1));
  let start={},used=new Set(),mega=new Set(), turn=false, beforeMove=false;
  for(const line of lines) {
    const [,tag,actor='',value='',...extra]=line.split('|');
    const side=actor.slice(0,2), other=side==='p1'?'p2':'p1';
    if(tag==='turn') {
      start={...active}; used=new Set(); mega=new Set(); turn=true; beforeMove=true; continue;
    }
    let choice;
    if(tag==='switch' || tag==='drag' || tag==='detailschange' || tag==='replace' || tag==='-formechange') {
      const species=value.split(',')[0];
      if(tag==='switch' && beforeMove && !extra.some(x=>x.startsWith('[from]'))) choice='switch:'+species;
      active[side]=id(species);
    }
    if(tag==='-mega') mega.add(side);
    if(tag==='upkeep' || tag==='faint') beforeMove=false;
    if(tag==='move' || tag==='cant') beforeMove=false;
    if(tag==='move' && !extra.some(x=>x.startsWith('[from]')) && id(value)!=='struggle') {
      choice=id(value)+(mega.has(side)?'+mega':'');
    }
    if(!turn || used.has(side) || !start[side] || !start[other]) continue;
    if(choice && !ignored.has(side)) {
      const state=start[side]+'/'+start[other]+'/act';
      samples.set(state+'|'+choice,[state,choice]);
    }
    if(choice || tag==='cant' || tag==='move' || tag==='drag') used.add(side);
  }
  if(!samples.size) return;
  games++;
  for(const [state,choice] of samples.values()) {
    const row=prior[state] ||= {};
    row[choice]=(row[choice]||0)+1; actions++;
  }
}
validate();
const ids=read('ids.json');
for(const replay of ids) observe(read('logs/'+replay+'.json'));
if(!actions) throw Error('No useful replay actions');
const table={};
for(const [state,counts] of Object.entries(prior)) {
  const max=Math.max(...Object.values(counts));
  table[state]=Object.fromEntries(Object.entries(counts).map(([key,count])=>
    [key,{q:0.5*count/max,n:Math.min(count,4)}]));
}
const simulationOnly={}, previous=read('../../policy.json').table;
const n=4000, evaluationGames=500, trainSeed=40001, evalSeed=110000000;
function score(policy,mode='eval') {
  const totals={wins:0,losses:0,draws:0};
  for(let i=0;i<evaluationGames;i++) {
    const outcome=play(evalSeed+i,policy,mode);
    totals[outcome===1?'wins':outcome===-1?'losses':'draws']++;
  }
  return totals;
}
const marginal = {};
for(const [state,row] of Object.entries(prior)) {
  const species=state.split('/')[0];
  const totals=marginal[species] ||= {};
  for(const [action,count] of Object.entries(row)) totals[action]=(totals[action]||0)+count;
}
// Reuse the fixed roster's known state names only. No scores are read from the old policy.
for(const state of Object.keys(previous)) {
  const [species,,phase]=state.split('/');
  if(phase!=='act' || !marginal[species]) continue;
  const totals=marginal[species], max=Math.max(...Object.values(totals));
  const row=table[state] ||= {};
  for(const [action,count] of Object.entries(totals)) row[action] ??= {q:0.25*count/max,n:1};
}
const initial=structuredClone(table);
for(let i=0;i<n;i++) {
  play(trainSeed+i,table,'train');
  play(trainSeed+i,simulationOnly,'train');
}
save('policy.json',{formatid,table});
const results={replayPlusRL:score(read('policy.json').table),sameBudgetRL:score(simulationOnly),
  replayOnly:score(initial),previous:score(previous),random:score({},'random')};
let sharedActions=0;
for(const [state,row] of Object.entries(initial)) for(const [action,entry] of Object.entries(row)) {
  if(table[state][action].n>entry.n) sharedActions++;
}
const report={formatid,downloaded:ids.length, gamesUsed:games, skippedIllusionOrDitto:skippedTeams,
  uniqueStateActionsSummedPerReplay:actions,replayInitializedActionsVisitedInRL:sharedActions,
  trainEpisodesPerArm:n,trainSeed,evaluationGamesPerArm:evaluationGames,evalSeed,results};
save('results.json',report);
console.log(report);

