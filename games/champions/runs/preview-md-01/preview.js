'use strict';
const fs=require('node:fs'), path=require('node:path');
const {Dex}=require('../../vendor/pokemon-showdown');
const {validate,play}=require('../../train');
const {practice,unseen,candidates,config,effectiveness}=require('../team-md-01/search');
const sun=require('../team-md-01/adopted.json');
const dex=Dex.mod('champions');
const save=(name,value)=>fs.writeFileSync(path.join(__dirname,name+'.json'),JSON.stringify(value,null,2));
const read=name=>JSON.parse(fs.readFileSync(path.join(__dirname,name+'.json')));
const cache=new Map();
function plans(team,foes){
  const key=[team,foes].map(list=>list.map(p=>p.species).join(',')).join('/');
  if(cache.has(key))return cache.get(key);
  const types=p=>dex.species.get(p.species).types;
  const advantage=(a,b)=>Math.max(...types(a).map(t=>effectiveness(t,types(b))));
  const matchup=team.map(p=>foes.map(q=>(advantage(p,q)-advantage(q,p))/3));
  const average=xs=>xs.reduce((a,b)=>a+b,0)/xs.length;
  const choices=[];
  for(let lead=0;lead<6;lead++)for(let a=0;a<6;a++)for(let b=a+1;b<6;b++){
    if(a===lead || b===lead)continue;
    const indices=[lead,a,b],order=indices.map(i=>team[i].species);
    const leadFit=average(matchup[lead]);
    const cover=average(foes.map((_,j)=>Math.max(...indices.map(i=>matchup[i][j]))));
    const features=[1,leadFit,cover];
    for(let i=0;i<6;i++)features.push(Number(indices.includes(i)),Number(i===lead),
      indices.includes(i)?average(matchup[i]):0,i===lead?Math.min(...matchup[i]):0);
    choices.push({order,features,typeScore:leadFit+cover});
  }
  if(choices.length!==60)throw Error('Expected 60 selections');
  cache.set(key,choices);
  return choices;
}
function best(options,score){return options.reduce((a,b)=>score(b)>score(a)?b:a);}
function preview(team,foes,policy,weights){
  if(policy==='random')return undefined;
  const options=plans(team,foes);
  const value=p=>p.features.reduce((sum,f,i)=>sum+f*weights[i],0);
  return best(options,policy==='type'?p=>p.typeScore:value).order;
}
function runBattle(roster,table,foes,i,seed,order){
  const cfg=config(roster,foes,i), enemy=cfg.opponent;
  // Alternate independently of the opponent's in-battle decision rule.
  const enemyType=Math.floor(i/foes.length)%2===1;
  cfg.preview={p1:order,p2:enemyType?preview(enemy,roster,'type'):undefined};
  return play(seed,table,'eval',cfg);
}
function trainPreview(roster,table){
  const weights=Array(27).fill(0);
  let state=214065;
  function random(){state=(Math.imul(state,1664525)+1013904223)>>>0;return state/4294967296;}
  for(let i=0;i<4000;i++){
    const choices=plans(roster,practice[i%practice.length]);
    const value=p=>p.features.reduce((sum,f,j)=>sum+f*weights[j],0);
    const chosen=random()<0.70?choices[Math.floor(random()*60)]:best(choices,value);
    const reward=runBattle(roster,table,practice,i,810000+i,chosen.order);
    const pred=Math.tanh(value(chosen));
    const rate=.045/(1+i/1600);
    chosen.features.forEach((x,j)=>{weights[j]+=rate*((reward-pred)*x-.002*weights[j]);});
  }
  return weights;
}
function evaluate(roster,table,weights,opponents=unseen,startSeed=850000){
  const outcomes={random:[],type:[],learned:[]};
  for(const [method,results] of Object.entries(outcomes))for(let i=0;i<800;i++){
    const order=preview(roster,opponents[i%opponents.length],method,weights);
    results.push(runBattle(roster,table,opponents,i,startSeed+i,order));
  }
  const stats=Object.fromEntries(Object.entries(outcomes).map(([k,r])=>[k,{
    wins:r.filter(x=>x===1).length,draws:r.filter(x=>x===0).length,
    winsPerOpponent:opponents.map((_,j)=>r.filter((x,i)=>i%opponents.length===j&&x===1).length)
  }]));
  // Paired win-indicator differences; repeated roster templates limit generalization.
  const comparisons={};
  for(const base of ['random','type']){
    const d=outcomes.learned.map((v,i)=>Number(v===1)-Number(outcomes[base][i]===1));
    const mean=d.reduce((a,b)=>a+b,0)/d.length;
    const se=Math.sqrt(d.reduce((s,v)=>s+(v-mean)**2,0)/(d.length*(d.length-1)));
    const halves=[0,400].map(start=>d.slice(start,start+400).reduce((a,b)=>a+b,0));
    comparisons[base]={difference:mean,lower95:mean-1.96*se,halves};
  }
  const passed=Object.values(comparisons).every(c=>c.lower95>0 && c.halves.every(x=>x>0));
  return {stats,comparisons,passed};
}
function experiment(name){
  const roster=candidates[name];validate(roster);
  let table=sun.table;
  if(name==='rush'){
    table={};
    for(let i=0;i<1600;i++)play(700000+i,table,'train',config(roster,practice,i));
  }
  const weights=trainPreview(roster,table);
  save(name+'-model',{team:roster,table,weights});
  const result=evaluate(roster,table,read(name+'-model').weights);
  save(name+'-result',result);
  console.log(name,JSON.stringify(result));
}
if(require.main===module){
  const name=process.argv[2]??'sun';
  if(!['sun','rush'].includes(name)) throw Error('Expected sun or rush');
  if(process.argv[3]==='confirm'){
    const pool=new Map(Object.values(candidates).concat(practice,unseen).flat().map(p=>[p.species,p]));
    const fresh=[
      'Heatran|Rotom-Wash|Garchomp|Mimikyu|Gholdengo|Golisopod',
      'Primarina|Lucario|Dragonite|Salamence|Baxcalibur|Venusaur',
      'Kingambit|Latios|Blastoise|Gardevoir|Garchomp|Mimikyu',
      'Dragapult|Heatran|Primarina|Gholdengo|Charizard|Golisopod',
    ].map(line=>line.split('|').map(n=>pool.get(n)));
    fresh.forEach(t=>validate(t));
    const m=read(name+'-model'),r=evaluate(m.team,m.table,m.weights,fresh,890000);
    save(name+'-confirmation',r);
    console.log(name,JSON.stringify(r));
  }else experiment(name);
}
module.exports={preview,runBattle,plans};

