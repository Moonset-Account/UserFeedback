/* cold core: plaintext catalog; gzip/zbe lazy-load. */
(function(){
"use strict";
var B=window.Binding=window.Binding||{},
el=function(t,c,x){var n=document.createElement(t);if(c)n.className=c;
if(x!=null)n.textContent=x;return n;},
q=function(u){B.fetches[u]=(B.fetches[u]||0)+1;return fetch(u);};
B.mod={};B.bytes={};B.cache={};B.pst={};B.fetches={};B.events=[];
B.loadModule=function(u){return B.mod[u]||(B.mod[u]=q(u)
.then(function(r){return r.text();}).then(function(s){B.bytes[u]=s.length;
var n=el("script");n.text=s;document.head.appendChild(n);n.remove();}));};
function lazy(it,k,url,dec){var c=B.cache[it.id]||(B.cache[it.id]={});
return c[k]||(c[k]=B.loadModule(url)
.then(function(){return B.fetchBytes(it[k]);}).then(dec));}
B.fetchText=function(u){return q(u).then(function(r){return r.text();});};
B.fetchBytes=function(u){return q(u).then(function(r){return r.arrayBuffer();})
.then(function(a){return new Uint8Array(a);});};
B.gzipText=function(it){return lazy(it,"gzip","/js/gzip-view.js",GzipView.decode);};
B.zbeText=function(it){return lazy(it,"zbe","/js/zbe-view.js",ZbeView.decode);};
B.firstLast=function(t){var c=Array.from(t);
return{head:c.slice(0,3).join(""),tail:c.slice(-3).join("")};};
function render(p,s){B.pst[p]=s;
var box=document.getElementById(p),body=box.querySelector(".panel-body");
box.querySelector(".panel-title").textContent=s.title;body.innerHTML="";
if(s.l)return void body.appendChild(el("p","muted","加载中…"));
if(s.e)return void body.appendChild(el("p","err",s.m||"解码失败"));
body.appendChild(el("p","mode","视图："+s.mode));
body.appendChild(el("p",null,"首："+s.head));
body.appendChild(el("p",null,"尾："+s.tail));
body.appendChild(el("pre","snippet",s.sn||""));}
function open(mode,p,it,pr,label){
render(p,{title:it.title+" · "+label,l:1,id:it.id,mode:mode});
return pr.then(function(t){var h=B.firstLast(t);
render(p,{title:it.title+" · "+label,id:it.id,mode:mode,
head:h.head,tail:h.tail,sn:t.slice(0,120)});
}).catch(function(e){if(mode==="gzip"){B.events.push({panel:p,fallback:1});
return B.openPlain(p,it);}
render(p,{title:it.title+" · "+label,e:1,id:it.id,mode:mode,m:String(e)});});}
B.openPlain=function(p,it){return open("plain",p,it,B.fetchText(it.plain),"明文");};
B.openGzip=function(p,it){return open("gzip",p,it,B.gzipText(it),"gzip");};
B.openZbe=function(p,it){return open("zbe",p,it,B.zbeText(it),"ZBE");};
B.start=function(){if(B.starting)return B.starting;
return B.starting=q("/data/catalog.json").then(function(r){return r.json();})
.then(function(d){B.catalog=d.manuscripts;
var list=document.getElementById("catalog");
if(list){B.catalog.forEach(function(it){var row=el("div","cat-row");
row.appendChild(el("span","cat-title",it.title));
"plain,gzip,zbe".split(",").forEach(function(m){var b=el("button",null,m);
b.dataset.id=it.id;b.dataset.mode=m;row.appendChild(b);});
list.appendChild(row);});}
B.ready=1;});};
if(document.readyState==="loading")
document.addEventListener("DOMContentLoaded",B.start);else B.start();
})();
