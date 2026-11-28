import { randomBytes, createCipheriv, createDecipheriv } from 'node:crypto';
import { readFileSync, writeFileSync, chmodSync, renameSync, statSync } from 'node:fs';
import { spawnSync } from 'node:child_process';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
const aad=Buffer.from('retireearly:v1');
function encrypt(key,raw){const iv=randomBytes(12),cipher=createCipheriv('aes-256-gcm',key,iv);cipher.setAAD(aad);const ct=Buffer.concat([cipher.update(raw),cipher.final(),cipher.getAuthTag()]);return {schema:1,algorithm:'AES-256-GCM',iv:iv.toString('base64'),ciphertext:ct.toString('base64')};}
function decrypt(key,d){const ct=Buffer.from(d.ciphertext,'base64'),dec=createDecipheriv('aes-256-gcm',key,Buffer.from(d.iv,'base64'));dec.setAAD(aad);dec.setAuthTag(ct.subarray(-16));return Buffer.concat([dec.update(ct.subarray(0,-16)),dec.final()]);}
if(process.argv[2]==='--selftest'){const key=randomBytes(32),raw=Buffer.from('{"private":true}'),d=encrypt(key,raw);assert.deepEqual(decrypt(key,d),raw);assert.throws(()=>decrypt(randomBytes(32),d));assert.notEqual(d.iv,encrypt(key,raw).iv);console.log('PASS: encryption, wrong-key rejection and unique nonce');}
else if(process.argv[2]==='--verify-remote'){
 const [data,path,url]=process.argv.slice(3);
 assert(url.startsWith('https://raw.githubusercontent.com/Liorkatz/gizbar/'));
 const key=Buffer.from(readFileSync(join(data,'dashboard-key-v3.hex'),'utf8').trim(),'hex');
 const local=readFileSync(path,'utf8');
 let remote=null;
 for(let n=0;n<6;n++){try{const res=await fetch(url+'?verify='+Date.now(),{cache:'no-store',signal:AbortSignal.timeout(12000)});if(res.ok){remote=await res.text();if(remote===local)break;}}catch{};await new Promise(resolve=>setTimeout(resolve,3000));}
 assert.equal(remote,local,'remote ciphertext mismatch');
 const e=JSON.parse(remote),k=await webcrypto.subtle.importKey('raw',key,{name:'AES-GCM'},false,['decrypt']);
 const raw=await webcrypto.subtle.decrypt({name:'AES-GCM',iv:Buffer.from(e.iv,'base64'),additionalData:aad,tagLength:128},k,Buffer.from(e.ciphertext,'base64'));
 const d=JSON.parse(new TextDecoder().decode(raw));assert.equal(d.schema,1);
 assert(d.daily&&d.portfolio&&d.manual&&Array.isArray(d.cycles));
 assert(d.advanced===null||d.advanced.schema===1);
 console.log('PASS: published remote ciphertext matches and decrypts through browser-compatible WebCrypto');
}
else{
const [data,out]=process.argv.slice(2);assert(data&&out);
const keyfile=join(data,'dashboard-key-v3.hex');
try{writeFileSync(keyfile,randomBytes(32).toString('hex')+'\n',{flag:'wx',mode:0o600});}catch(e){if(e.code!=='EEXIST')throw e;}
chmodSync(keyfile,0o600);assert.equal(statSync(keyfile).mode&0o777,0o600);
const hex=readFileSync(keyfile,'utf8').trim();assert(/^[0-9a-f]{64}$/.test(hex));const key=Buffer.from(hex,'hex');
const script=join(dirname(fileURLToPath(import.meta.url)),'github_dashboard.py');
const p=spawnSync('python3',['-c','import sys,json; sys.path.insert(0,sys.argv[1]); import github_dashboard as d; from pathlib import Path; print(json.dumps(d.snapshot(Path(sys.argv[2])),ensure_ascii=False,allow_nan=False))',dirname(script),data],{encoding:'utf8',maxBuffer:2*1024*1024});
if(p.status!==0)throw Error('snapshot generation failed');const raw=Buffer.from(p.stdout);const d=JSON.parse(p.stdout);assert.equal(d.schema,1);const sealed=encrypt(key,raw);assert.deepEqual(decrypt(key,sealed),raw);writeFileSync(out+'.tmp',JSON.stringify(sealed)+'\n',{mode:0o600});renameSync(out+'.tmp',out);console.log('PASS: encrypted research snapshot created; no private values logged');
}
