const fs = require('fs'), vm = require('vm');
function matchBrace(s, start){
  let depth=0, i=start, inStr=null, esc=false;
  for(; i<s.length; i++){
    const c=s[i];
    if(inStr){ if(esc){esc=false;continue;} if(c==='\\'){esc=true;continue;} if(c===inStr) inStr=null; continue; }
    if(c==='"'||c==="'"||c==='`'){inStr=c;continue;}
    if(c==='{') depth++;
    else if(c==='}'){ depth--; if(depth===0) return i+1; }
  }
  return -1;
}
function extractFn(s, name){
  const re = new RegExp('function\\s+'+name+'\\s*\\(');
  const m = re.exec(s);
  if(!m) return null;
  const b = s.indexOf('{', m.index);
  return s.slice(m.index, matchBrace(s, b));
}
function buildDecoder(s){
  const rotRe = /\}\)\((_0x[0-9a-f]+),\s*(\d+)\);/;
  const m = rotRe.exec(s);
  const arrayName = m[1];
  const before = s.slice(Math.max(0, m.index-1200), m.index);
  const cms = [...before.matchAll(/const\s+_0x[0-9a-f]+\s*=\s*(_0x[0-9a-f]+);/g)];
  const decName = cms[cms.length-1][1];
  const iifeStart = s.lastIndexOf('(function', m.index);
  const iife = s.slice(iifeStart, m.index + m[0].length);
  const arrFn = extractFn(s, arrayName), decFn = extractFn(s, decName);
  const code = arrFn + '\n' + decFn + '\n' + iife + '\n;globalThis.__dec = ' + decName + ';';
  const sandbox = { console, Buffer, process: { platform: 'linux', env: {} } };
  sandbox.require = function(){ return new Proxy(function(){}, {get:()=>(()=>''), apply:()=>''}); };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(code, sandbox, {timeout: 10000});
  return { dec: sandbox.__dec, decName, arrayName };
}

function deobFile(file, outFile){
  let s = fs.readFileSync(file, 'utf8');
  const { dec, decName } = buildDecoder(s);
  // aliases
  const aliases = new Set([decName]);
  for(const m of s.matchAll(/const\s+(_0x[0-9a-f]+)\s*=\s*(_0x[0-9a-f]+);/g)){
    if(m[2] === decName) aliases.add(m[1]);
  }
  const aliasAlt = [...aliases].map(a=>a.replace('$','\\$')).join('|');
  // cache decode
  const cache = new Map();
  const D = n => { if(!cache.has(n)) { let v; try{ v = dec(n); }catch(e){ v = undefined; } cache.set(n, v); } return cache.get(n); };
  // first replace object-property args: find all object consts with numeric props
  const objMap = new Map();
  for(const m of s.matchAll(/const\s+(_0x[0-9a-f]+)\s*=\s*\{([^{}]*)\};/g)){
    const props = {};
    for(const pm of m[2].matchAll(/(_0x[0-9a-f]+)\s*:\s*(\d+)/g)) props[pm[1]] = parseInt(pm[2],10);
    if(Object.keys(props).length) objMap.set(m[1], props);
  }
  let out = s.replace(new RegExp('(?:'+aliasAlt+')\\((_0x[0-9a-f]+)\\.(_0x[0-9a-f]+)\\)', 'g'), (mm, obj, prop)=>{
    const p = objMap.get(obj); if(p && prop in p) { const v = D(p[prop]); if(typeof v==='string') return JSON.stringify(v); }
    return mm;
  });
  // then numeric literal calls
  let count=0;
  out = out.replace(new RegExp('(?:'+aliasAlt+')\\((\\d+)\\)', 'g'), (mm, nStr)=>{
    const v = D(parseInt(nStr,10));
    if(typeof v === 'string'){ count++; return JSON.stringify(v); }
    return mm;
  });
  fs.writeFileSync(outFile, out);
  console.log(file, '->', outFile, 'replaced', count, 'aliases', [...aliases].join(','));
}
deobFile(process.argv[2], process.argv[3]);
