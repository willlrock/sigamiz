/* Compile browser scripts without running them or making network requests. */
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..','frontend');
// UTF-8 text decoded as cp1252 shows up as "â€", "â†" (arrows), "Ãx" or "Ðx" sequences.
const mojibake=/�|â[€†„]|[ÃÐ][\u0080-¿Œ-™]|ï»¿/;
let count=0;
for(const name of fs.readdirSync(root)){
 const source=fs.readFileSync(path.join(root,name),'utf8');
 if(/\.(html|js|css)$/.test(name)&&mojibake.test(source))throw Error(`${name}: invalid text encoding`);
 if(name.endsWith('.js')){new vm.Script(source,{filename:name});count++;}
 if(name.endsWith('.html'))for(const match of source.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi)){
  if(/\bsrc\s*=/.test(match[1])||/application\/ld\+json/.test(match[1]))continue;
  new vm.Script(match[2],{filename:name});count++;
 }
}
console.log(`Checked ${count} browser scripts`);
