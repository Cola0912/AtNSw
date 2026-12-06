'use strict';
const model=require('./rush-model.json');
const {preview,runBattle}=require('./preview');
const {unseen}=require('../team-md-01/search');
const {Dex}=require('../../vendor/pokemon-showdown');
if(process.argv[2]==='pick'){
  const dex=Dex.mod('champions');
  const six=process.argv.slice(3).map(name=>dex.species.get(name));
  if(six.length!==6 || new Set(six.map(s=>s.id)).size!==6 || six.some(s=>!s.exists)){
    throw Error('Supply six distinct Showdown species names');
  }
  console.log(preview(model.team,six.map(s=>({species:s.name})),'learned',model.weights));
}else{
  const seed=Number(process.argv[2]??850000);
  if(!Number.isSafeInteger(seed))throw Error('Invalid evaluation seed');
  const winsPerOpponent=unseen.map(()=>0);
  let draws=0;
  for(let i=0;i<800;i++){
    const index=i%unseen.length;
    const order=preview(model.team,unseen[index],'learned',model.weights);
    const r=runBattle(model.team,model.table,unseen,i,seed+i,order);
    if(r===1)winsPerOpponent[index]++;
    if(!r)draws++;
  }
  console.log({seed,games:800,wins:winsPerOpponent.reduce((a,b)=>a+b),draws,winsPerOpponent});
}
