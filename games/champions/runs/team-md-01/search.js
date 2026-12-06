'use strict';
const {team,validate,play}=require('../../train');
const {Dex,Teams}=require('../../vendor/pokemon-showdown');
const fs=require('node:fs'), path=require('node:path');
const dex=Dex.mod('champions');
const sets = [
 ['Heatran','Flash Fire','Air Balloon','Modest','hp spa','Flamethrower','Earth Power','Flash Cannon','Dark Pulse'],
 ['Primarina','Torrent','Assault Vest','Modest','hp spa','Moonblast','Surf','Ice Beam','Energy Ball'],
 ['Mimikyu','Disguise','Life Orb','Jolly','atk spe','Play Rough','Shadow Claw','Shadow Sneak','Swords Dance'],
 ['Dragonite','Multiscale','Lum Berry','Adamant','atk spe','Extreme Speed','Earthquake','Ice Spinner','Dragon Dance'],
 ['Gholdengo','Good as Gold','Choice Specs','Modest','spa spe','Make It Rain','Shadow Ball','Thunderbolt','Power Gem'],
 ['Salamence','Intimidate','Salamencite','Jolly','atk spe','Double-Edge','Earthquake','Dragon Claw','Dragon Dance'],
 ['Golisopod','Emergency Exit','Sitrus Berry','Adamant','hp atk','First Impression','Liquidation','Leech Life','Aqua Jet'],
 ['Baxcalibur','Thermal Exchange','Never-Melt Ice','Jolly','atk spe','Icicle Spear','Earthquake','Glaive Rush','Ice Shard'],
 ['Latios','Levitate','Latiosite','Timid','spa spe','Draco Meteor','Psychic','Aura Sphere','Ice Beam'],
 ['Kingambit','Supreme Overlord','Black Glasses','Adamant','hp atk','Kowtow Cleave','Sucker Punch','Iron Head','Swords Dance'],
 ['Dragapult','Infiltrator','Choice Band','Jolly','atk spe','Dragon Darts','Phantom Force','U-turn','Steel Wing'],
 ['Rotom-Wash','Levitate','Choice Scarf','Timid','spa spe','Hydro Pump','Thunderbolt','Volt Switch','Shadow Ball'],
];
const pool=new Map(team.map(p=>[p.species,p]));
for(const [species,ability,item,nature,spread,...moves] of sets) {
 const evs=Object.fromEntries(spread.split(' ').map(stat=>[stat,32]));
 evs[evs.hp?'spd':'hp']=2;
 pool.set(species,{species,name:species,level:50,ability,item,nature,evs,moves});
}
function party(names){return names.split('|').map(n=>pool.get(n));}
const candidates={
 original:team,
 steelFairy:party('Heatran|Primarina|Mimikyu|Garchomp|Salamence|Gholdengo'),
 sun:party('Charizard|Venusaur|Garchomp|Primarina|Kingambit|Mimikyu'),
 priority:party('Dragonite|Mimikyu|Kingambit|Primarina|Garchomp|Heatran'),
 latios:party('Latios|Baxcalibur|Heatran|Primarina|Golisopod|Mimikyu'),
 rush:party('Salamence|Dragapult|Gholdengo|Primarina|Mimikyu|Lucario'),
};
const practice=[
 candidates.original,candidates.steelFairy,candidates.latios,
 party('Dragapult|Gholdengo|Mimikyu|Primarina|Salamence|Rotom-Wash'),
 party('Baxcalibur|Blastoise|Dragonite|Kingambit|Heatran|Gardevoir'),
];
const unseen=[
 party('Latios|Heatran|Kingambit|Rotom-Wash|Primarina|Garchomp'),
 party('Dragonite|Gholdengo|Mimikyu|Baxcalibur|Lucario|Blastoise'),
 party('Salamence|Golisopod|Venusaur|Gardevoir|Dragapult|Heatran'),
 party('Charizard|Primarina|Kingambit|Garchomp|Mimikyu|Rotom-Wash'),
];
function effectiveness(type,types) {
 return dex.getImmunity(type,types)?2**dex.getEffectiveness(type,types):0;
}
function score(battle,side,[command,key]){
 const self=side.active[0],target=side.foe.active[0];
 if(command.startsWith('switch')) {
   const incoming=side.pokemon[Number(command.split(' ')[1])-1];
   const exposure=p=>Math.max(...target.getTypes().map(t=>effectiveness(t,p.getTypes())));
   return .13*(exposure(self)-exposure(incoming))-.16;
 }
 const m=dex.moves.get(key.split('+')[0]);
 const power=m.basePower*(m.multihit?3:1)*(m.accuracy===true?1:m.accuracy/100);
 const stab=self.hasType(m.type)?1.5:1;
 const offense=self.storedStats[m.category==='Physical'?'atk':'spa'];
 const defense=target.species.baseStats[m.category==='Physical'?'def':'spd']+50;
 return .32*Math.min(3,power/100*stab*effectiveness(m.type,target.getTypes())*offense/defense)
   +(key.endsWith('+mega')?.16:0)+(m.priority>0 && target.hp/target.maxhp<.25?.2:0);
}
const config=(roster,opponents,i)=>({team:roster,opponent:opponents[i%opponents.length],
 smartEnemy:Math.floor(i/opponents.length)%4!==0,score});
function assess(roster,table,opponents,start,count,usePrior=true) {
 const wins=Array(opponents.length).fill(0);let draws=0;
 for(let i=0;i<count;i++) {
   const cfg=config(roster,opponents,i);
   // Legacy policy had no tactical prior; keep its exact policy for the benchmark.
   if(!usePrior) cfg.score=(b,s,o)=>s.id==='p1'?0:score(b,s,o);
   const r=play(start+i,table,'eval',cfg);
   if(r===1)wins[i%wins.length]++;
   if(!r)draws++;
 }
 return {wins:wins.reduce((a,b)=>a+b),draws,games:count,winsPerOpponent:wins};
}
const store=(file,obj)=>fs.writeFileSync(path.join(__dirname,file),JSON.stringify(obj,null,2));
const read=file=>JSON.parse(fs.readFileSync(path.join(__dirname,file)));
module.exports={practice,unseen,candidates,config,effectiveness};
if(require.main===module) {
for(const roster of [...Object.values(candidates),...practice,...unseen]) validate(roster);
if(process.argv[2]==='check') process.exit(0);
if(process.argv[2]==='adopted') {
 const a=read('adopted.json');
 const seed=Number(process.argv[3] ?? 730000);
 if(!Number.isSafeInteger(seed)) throw Error('Invalid evaluation seed');
 const outcome=assess(a.team,a.table,unseen,seed,640,a.name!=='previous');
 console.log(outcome);
 if(seed===740000) store('confirmation.json',{seed,adopted:a.name,...outcome});
} else {
 const results={}, policies={};
 for(const [name,roster] of Object.entries(candidates)){
   const table={};
   for(let i=0;i<1600;i++)play(700000+i,table,'train',config(roster,practice,i));
   results[name]=assess(roster,table,practice,720000,320);
   policies[name]=table;
   console.log(name,results[name].wins);
 }
 const selected=Object.keys(results).sort((a,b)=>results[b].wins-results[a].wins)[0];
 const legacy=read('../replay-md-01/policy.json').table;
 const final={candidate:assess(candidates[selected],policies[selected],unseen,730000,640),
   retrainedOriginal:assess(team,policies.original,unseen,730000,640),
   previous:assess(team,legacy,unseen,730000,640,false)};
 const adopt=final.candidate.wins>=Math.max(final.retrainedOriginal.wins,final.previous.wins)?selected:
   final.retrainedOriginal.wins>=final.previous.wins?'original':'previous';
 const roster=candidates[adopt]??team;
 store('adopted.json',{formatid:'gen9championsbssregmd',name:adopt,team:roster,table:policies[adopt]??legacy});
 fs.writeFileSync(path.join(__dirname,'team.txt'),Teams.export(roster));
 store('results.json',{episodesPerCandidate:1600,selection:results,selected,final,adopt,
   practice:practice.map(t=>t.map(p=>p.species)),unseen:unseen.map(t=>t.map(p=>p.species))});
 console.log(selected,final,adopt);
}




}
