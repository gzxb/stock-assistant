import {defineConfig} from 'vite';
import {readFileSync} from 'node:fs';
let port=8765;
try{
 const saved=JSON.parse(readFileSync(new URL('../runtime/server.json',import.meta.url),'utf8')).port;
 if(Number.isInteger(saved)&&saved>=1024&&saved<=65535)port=saved;
}catch{}
export default defineConfig({server:{host:'127.0.0.1',proxy:{'/api':`http://127.0.0.1:${port}`}}});
