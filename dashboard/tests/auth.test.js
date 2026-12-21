import test from 'node:test';
import assert from 'node:assert/strict';
import {authorized,cookieHeader,validatePassword} from '../lib/auth.js';
import authHandler from '../api/auth.js';
import dataHandler from '../api/data.js';

function response(){return {headers:{},code:200,setHeader(k,v){this.headers[k]=v},status(n){this.code=n;return this},json(v){this.data=v;return this}}}
test('未配置安全密钥时默认拒绝',()=>{const original={...process.env};delete process.env.DASHBOARD_PASSWORD;delete process.env.SESSION_SECRET;assert.equal(authorized({headers:{}}),false);Object.assign(process.env,original)});
test('密码登录、Cookie 签名及篡改拒绝', async()=>{
 process.env.DASHBOARD_PASSWORD='a_strong_password_123';process.env.SESSION_SECRET='0123456789abcdef0123456789abcdef';
 assert.equal(validatePassword('wrong'),false);assert.equal(validatePassword('a_strong_password_123'),true);
 const res=response();await authHandler({method:'POST',headers:{},body:{password:'a_strong_password_123'}},res);
 assert.equal(res.code,200);
 const cookie=res.headers['Set-Cookie'].split(';')[0];assert.equal(authorized({headers:{cookie}}),true);
 assert.equal(authorized({headers:{cookie:cookie.replace(/.$/,'X')}}),false);
 const out=response();await dataHandler({method:'GET',headers:{}},out);assert.equal(out.code,401);
});

test('看板接口剔除历史买点榜预测，保留新旧交接的顺序和研究字段',async t=>{
 process.env.DASHBOARD_PASSWORD='a_strong_password_123';process.env.SESSION_SECRET='0123456789abcdef0123456789abcdef';
 const rows=[{code:'600001',rank:1,current_price:10},{code:'000002',rank:2,selection_reason:'研究依据'}];
 const buy={schema_version:'trend_buy_handoff_v3',status:'COMPLETE',shadow:false,items:rows};
 const legacy={...rows[0],prediction:{prediction_zone:[9,11]}};
 t.mock.method(globalThis,'fetch',async url=>String(url).endsWith('/trend_buy_handoff.json')
  ? {ok:true,json:async()=>({...buy,items:[legacy,rows[1]]})} : {status:404});
 const cookie=cookieHeader({headers:{}}).split(';')[0];
 const res=response();
 await dataHandler({method:'GET',headers:{cookie}},res);
 assert.deepEqual(res.data.datasets.buyHandoff,buy);
 assert.ok(legacy.prediction);
});
