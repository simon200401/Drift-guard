const fs=require('fs'),vm=require('vm'),assert=require('assert');
const src=fs.readFileSync(__dirname+'/index.html','utf8').split('<script>')[1].split('</script>')[0];
const nodes={};
const document={body:{classList:{remove(){},toggle(){}}},getElementById:id=>nodes[id]??={showModal(){this.open=true},close(){this.open=false}},addEventListener(){},querySelector:()=>({scrollIntoView(){}})};
for(const innerWidth of [390,1280])vm.runInNewContext(src+`
assert.equal(stories.length,2);
for(const [i,s] of stories.entries()){
  act('scene',i);
  const shows=x=>assert($('app').innerHTML.includes(x),x);
  shows(s.focus);
  for(let j=0;j<s.turns.length;j++){
    act('turn',j);shows(s.turns[j][1]);
    act('history');assert($('detail').innerHTML.includes(s.turns[j][0]));
    if(j+1<s.turns.length)assert(!$('detail').innerHTML.includes(s.turns[j+1][0]));
    act('close')
  }
  act('compare');assert($('detail').innerHTML.includes(s.plain)&&$('detail').innerHTML.includes(s.guided));act('close');
  act('plain');shows(s.next);shows(s.plain);
  for(let j=0;j<2;j++){
    act('guided');shows(s.next);shows(s.guided);
    act('choose',j);shows(s.options[j][1]);
    act('history');assert($('detail').innerHTML.includes(s.guided)&&!$('detail').innerHTML.includes(s.plain));act('close')
  }
  act('prev');shows(s.guided);act('prev');shows(s.focus);
  act('reset');shows(s.focus);assert(!$('app').innerHTML.includes('undefined'))
}
`,{document,window:{scrollTo(){}},innerWidth,assert})
console.log('Both scenarios, histories, branches, decisions and resets OK')
