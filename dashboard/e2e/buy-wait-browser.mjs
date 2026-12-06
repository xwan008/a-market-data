// Browser + actual API handlers; external GitHub/Airtable transport replay only.
// Exact archived handoff bytes and original schema3 snapshot are not rewritten.
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {readFile} from 'node:fs/promises';
import {resolve,extname} from 'node:path';
import {chromium} from 'playwright';
import auth from '../api/auth.js';
import data from '../api/data.js';
import {buyWaitObservation} from '../src/model.js';
const fixture=JSON.parse(await readFile(new URL('../tests/fixtures/buy-wait-20261203.json',import.meta.url),'utf8'));
const raw=await readFile(new URL('../tests/fixtures/buy-handoff-20261202.raw.json',import.meta.url));
assert.deepEqual(JSON.parse(raw),fixture.buy);
const snapshot=fixture.snapshots.at(-1), day=fixture.buy.trade_date;
process.env.DASHBOARD_PASSWORD='fixture-test-password';
process.env.SESSION_SECRET='fixture-only-test-secret-at-least-32-characters';
delete process.env.VERCEL;
delete process.env.AIRTABLE_TOKEN;
let mismatch=false;
const network=globalThis.fetch;
globalThis.fetch=async (url,options)=>{
 const u=new URL(url);
 if(u.hostname!=='raw.githubusercontent.com')throw Error('unexpected upstream '+u.hostname);
 const reply=v=>new Response(JSON.stringify(v),{status:200});
 if(u.pathname.endsWith('/research/trend_buy_handoff.json'))return new Response(mismatch?Buffer.concat([raw,Buffer.from('\n')]):raw,{status:200});
 if(u.pathname.endsWith('/research/intraday_focus_snapshot.json'))return reply(snapshot);
 if(u.pathname.endsWith('/research/trend_registry.json'))return reply({result_kind:'a_share_trend_registry',trade_date:day});
 if(u.pathname.endsWith('/research/trend_handoff.json'))return reply({result_kind:'a_share_trend_handoff',trade_date:day,signals:[{market_state:'趋势确认'}]});
 throw Error('unexpected fixture path '+u.pathname);
};
const dist=resolve('dist');
const mime={'.html':'text/html','.js':'text/javascript','.css':'text/css','.svg':'image/svg+xml','.png':'image/png','.woff2':'font/woff2','.ico':'image/x-icon'};
const server=createServer(async(req,res)=>{
 try{
  const u=new URL(req.url,'http://127.0.0.1');
  if(u.pathname==='/api/auth'||u.pathname==='/api/data'){
   let body='';for await(const b of req)body+=b;
   req.body=body;
   res.status=n=>{res.statusCode=n;return res};
   res.json=v=>{res.setHeader('Content-Type','application/json');res.end(JSON.stringify(v));return res};
   return await (u.pathname==='/api/auth'?auth:data)(req,res);
  }
  const path=resolve(dist,'.'+(u.pathname==='/'?'/index.html':u.pathname));
  if(!path.startsWith(dist+'/')){res.writeHead(404);return res.end();}
  try{const buf=await readFile(path);res.setHeader('Content-Type',mime[extname(path)]||'application/octet-stream');res.end(buf);}
  catch{res.writeHead(404);res.end();}
 }catch(e){res.writeHead(500);res.end(String(e));}
});
let browser;
try{
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 const base='http://127.0.0.1:'+server.address().port;
 assert.equal((await network(base+'/api/data')).status,401);
 browser=await chromium.launch({headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000},timezoneId:'Asia/Shanghai'});
 await page.clock.setFixedTime(new Date('2026-12-03T14:28:00+08:00'));
 const errors=[];page.on('pageerror',e=>errors.push(String(e)));
 await page.goto(base);
 await page.getByLabel('访问密码').fill(process.env.DASHBOARD_PASSWORD);
 await page.getByRole('button',{name:'进入工作台'}).click();
 await page.locator('.side-nav button').filter({hasText:'趋势买点'}).click();
 await page.locator('tbody tr').filter({hasText:'002409'}).click();
 const evidence=page.locator('.buy-inspector');
 await evidence.getByText('盘中观察 · 不改变昨晚 WAIT').waitFor();
 await evidence.getByText('已采样分钟进入参考',{exact:false}).waitFor();
 await evidence.getByText('原情景赔率不足',{exact:false}).waitFor();
 await evidence.getByText('实际盘中独立操作建议：未提供',{exact:false}).waitFor();
 assert.match(await evidence.innerText(),/非买点/);
 assert.match(await evidence.innerText(),/WAIT/);
 const first=await page.evaluate(async()=>await(await fetch('/api/data')).json());
 assert.equal(first.sourceBlobs.buyHandoff,fixture.sha);
 assert.equal(first.datasets.buyHandoff.items[0].entry_zone,null);
 assert.equal(buyWaitObservation(first.datasets.buyHandoff,first.datasets.buyHandoff.items[0],first.datasets.focusSnapshot,snapshot.trade_date,first.sourceBlobs.buyHandoff).matched,true);
 mismatch=true;
 await page.reload();
 await page.locator('.side-nav button').filter({hasText:'趋势买点'}).click();
 await page.locator('tbody tr').filter({hasText:'002409'}).click();
 await page.locator('.buy-inspector').getByText('未取得当日配对的有效行情',{exact:false}).waitFor();
 const second=await page.evaluate(async()=>await(await fetch('/api/data')).json());
 assert.notEqual(second.sourceBlobs.buyHandoff,fixture.sha);
 assert.equal(buyWaitObservation(second.datasets.buyHandoff,second.datasets.buyHandoff.items[0],second.datasets.focusSnapshot,snapshot.trade_date,second.sourceBlobs.buyHandoff).matched,false);
 assert.deepEqual(errors,[]);
 console.log('WAIT_BROWSER_API_ARCHIVE_REPLAY_OK: exact SHA, auth, matched evidence, mismatch fail closed');
}finally{
 globalThis.fetch=network;
 if(browser)await browser.close();
 server.closeAllConnections();await new Promise(r=>server.close(r));
}
