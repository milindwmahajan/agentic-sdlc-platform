// Baked-in controller; no package scripts, installs, shell strings or network.
const fs=require('node:fs'), path=require('node:path'), {spawnSync}=require('node:child_process');
const {stripTypeScriptTypes}=require('node:module');
const suffixes=new Set(['.ts','.mts','.cts','.tsx','.js','.mjs','.cjs']);
function files(root){return fs.readdirSync(root,{recursive:true}).filter(p=>fs.statSync(path.join(root,p)).isFile()).sort();}
function testFile(p){return suffixes.has(path.extname(p))&&(p.startsWith('tests/')||/\.(test|spec)\./.test(path.basename(p)));}
function command(argv,cwd,input){
 const r=spawnSync('/usr/local/bin/node',argv,{cwd,input,encoding:'utf8',timeout:90000,maxBuffer:300000,env:{PATH:'/usr/local/bin:/usr/bin:/bin',HOME:'/tmp',TMPDIR:'/tmp',NODE_NO_WARNINGS:'1'}});
 return {code:r.status??2,stdout:r.stdout||'',summary:((r.stdout||'')+(r.stderr||'')+(r.error?.message||'')).slice(-12000)};
}
function stage(source,target){fs.cpSync(source,target,{recursive:true});if(fs.existsSync('/opt/deps/node_modules'))fs.symlinkSync('/opt/deps/node_modules',path.join(target,'node_modules'));}
function lint(root,preset){
 const issues=[];let summary='';
 for(const file of files(root).filter(p=>suffixes.has(path.extname(p)))){
  let r;
  try {
   if(file.endsWith('.tsx'))throw new Error('Native Node execution does not support JSX/TSX');
   if(/\.(ts|mts|cts)$/.test(file)){
    const code=stripTypeScriptTypes(fs.readFileSync(path.join(root,file),'utf8'),{mode:'strip'});
    r=command(['--check','--input-type='+ (file.endsWith('.cts')?'commonjs':'module')],root,code);
   }else r=command(['--check',file],root);
  }catch(e){r={code:1,summary:String(e)};}
  if(r.code){issues.push({code:'NODE-SYNTAX',path:file,line:1,column:1});summary+=file+': '+r.summary+'\n';}
 }
 if(preset[0]==='tsc'){
  const r=command(['/opt/typescript/lib/tsc.js','--noEmit','--pretty','false'],root);
  if(r.code){summary+=r.summary;const match=r.summary.match(/([^\n]+)\((\d+),(\d+)\): error (TS\d+)/);const file=match?.[1];issues.push({code:match?.[4]||'TSC-FAILED',path:files(root).includes(file)?file:'tsconfig.json',line:Number(match?.[2]||1),column:Number(match?.[3]||1)});}
 }
 return {kind:'lint',status:issues.length?'failed':'passed',tests:null,summary:summary.slice(-12000)|| (preset[0]==='tsc'?'Syntax and tsc --noEmit passed':'Syntax checks passed; type checking not selected'),issues};
}
function test(root,kind){
 const selected=files(root).filter(testFile);
 if(!selected.length)return {kind,status:'failed',tests:0,failures:0,errors:1,skipped:0,test_modules:[],summary:'No test files discovered'};
 const r=command(['--experimental-strip-types','--test','--test-concurrency=1','--test-reporter=/opt/sdlc/reporter.cjs',...selected],root);
 let counts;
 try{counts=JSON.parse(r.stdout);if(!Number.isInteger(counts.tests))throw new Error();}
 catch{counts={tests:0,failures:0,errors:1,skipped:0,test_modules:[]};}
 return {kind,...counts,status:r.code===0&&counts.tests>0&&!counts.failures&&!counts.errors&&!counts.skipped?'passed':'failed',summary:r.summary||'Native node:test execution finished'};
}
try{
 const policy=JSON.parse(fs.readFileSync('/sdlc-policy.json','utf8'));
 if(JSON.stringify(policy.test_command)!=='["node","--test"]'||!['["node","--check"]','["tsc","--noEmit"]'].includes(JSON.stringify(policy.lint_command)))throw new Error('Unsupported trusted preset');
 stage('/input','/tmp/work');
 const check=lint('/tmp/work',policy.lint_command);
 if(process.argv[2]==='format'){
  const contents=Object.fromEntries(files('/input').map(p=>[p,fs.readFileSync('/input/'+p,'utf8')]));
  process.stdout.write(JSON.stringify({files:contents,issues:check.issues}));process.exit(check.status==='passed'?0:1);
 }
 stage('/regression','/tmp/regression');
 const evidence=[check,test('/tmp/work','unit_tests'),test('/tmp/regression','regression_tests')];
 process.stdout.write(JSON.stringify(evidence));process.exit(evidence.every(e=>e.status==='passed')?0:1);
}catch(e){process.stderr.write(String(e));process.exit(2);}
