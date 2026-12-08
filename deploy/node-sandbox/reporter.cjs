// Trusted reporter; candidate stdout is not interpreted as evidence.
const path = require('node:path');
module.exports = async function* (events) {
 const result={tests:0,failures:0,errors:0,skipped:0,test_modules:[],failure_details:[]};
 const modules=new Set();
 for await(const {type,data} of events){
  if(type!=='test:pass'&&type!=='test:fail')continue;
  if(data.details?.type==='suite')continue;
  const file=data.file ? path.relative(process.cwd(),data.file).split(path.sep).join('/') : '';
  // A module containing no registered tests must not masquerade as a passing test.
  if(data.name===data.file || (data.file && path.resolve(data.name)===path.resolve(data.file))){
   if(type==='test:fail')result.errors++;
   continue;
  }
  result.tests++;
  if(type==='test:fail'){result.failures++;if(result.failure_details.length<20)result.failure_details.push({test:data.name,file,message:String(data.details?.error?.message||'Test failed').slice(0,2000),stack:String(data.details?.error?.stack||'').slice(0,2000)});}
  if(data.skip||data.todo)result.skipped++;
  if(file&&!file.startsWith('../'))modules.add(file);
 }
 result.test_modules=[...modules].sort();
 yield JSON.stringify(result);
};
