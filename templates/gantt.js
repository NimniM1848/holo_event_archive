// 同時間帯ビュー: 縦がタレント、横が時刻。データは data.js の window.EVENT_DATA。
(function(){
  var d=document,data=window.EVENT_DATA,box=d.getElementById('gantt');
  if(!box||!data)return;
  var selD=d.getElementById('g-day'),prev=d.getElementById('g-prev'),next=d.getElementById('g-next'),
      slider=d.getElementById('g-time'),label=d.getElementById('g-time-label'),reset=d.getElementById('g-reset'),
      cnt=d.getElementById('g-count'),list=d.getElementById('g-list'),tip=d.getElementById('g-tip'),
      regBar=d.getElementById('g-region'),region='all',cursor=null,state=null;
  var root=box.getAttribute('data-root');
  var MAX=48*60; // 横軸は翌日の24時まで

  function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
  // 24時以降は 25:00 のように書く
  function clock(m){var h=Math.floor(m/60),mm=m%60;return h+':'+(mm<10?'0':'')+mm;}
  function dayStart(s){return Date.parse(s+'T00:00:00+09:00')/1000;}
  function hasG(groups,g){return g==='all'||(' '+groups+' ').indexOf(' '+g+' ')>=0;}
  function url(v){return 'https://www.youtube.com/watch?v='+encodeURIComponent(v.i);}
  function range(r){return (r.carry?'前日 ':'')+clock(r.carry?r.s+1440:r.s)+' 〜 '+clock(r.e)+(r.v.a?'':'（開始は予定などの時刻）');}

  function collect(day){
    var base=dayStart(day),rows=[];
    data.videos.forEach(function(v){
      var s=Math.round((v.ts-base)/60),e=s+Math.max(v.m,1),carry=v.d<day;
      if(v.d!==day&&!(carry&&e>0&&s>-1440*2))return;
      if(!hasG(data.talents[v.c].groups,region))return;
      rows.push({v:v,s:s,e:e,carry:carry});
    });
    var own=rows.filter(function(r){return !r.carry;});
    if(!own.length)return {rows:[],lo:0,hi:0};
    var lo=Math.floor(Math.min.apply(null,own.map(function(r){return r.s;}))/60)*60;
    var hi=Math.min(MAX,Math.ceil(Math.max.apply(null,own.map(function(r){return r.e;}))/60)*60);
    // 前日から続く配信は、表示する時間帯に重なるものだけ
    rows=rows.filter(function(r){return !r.carry||r.e>lo;});
    return {rows:rows,lo:lo,hi:Math.max(hi,lo+60)};
  }

  function draw(){
    var day=selD.value;
    state=collect(day);
    var rows=state.rows,lo=state.lo,hi=state.hi,span=hi-lo;
    prev.disabled=selD.selectedIndex<=0;
    next.disabled=selD.selectedIndex>=selD.options.length-1;
    tip.hidden=true;
    if(!rows.length){box.innerHTML='<p class="mu" style="padding:12px">この日の配信はありません。</p>';slider.disabled=true;cursor=null;listing();return;}
    slider.disabled=false;slider.min=lo;slider.max=hi;
    if(cursor!==null&&(cursor<lo||cursor>hi))cursor=null;
    var pct=function(m){return (m-lo)/span*100;};
    var hours='',grid='';
    for(var h=lo;h<=hi;h+=60){
      if(h<hi){hours+='<span class="gh" style="left:'+pct(h)+'%">'+(h/60)+'時</span>';}
      grid+='<i class="gl-v'+(h===1440?' mid':'')+'" style="left:'+pct(h)+'%"></i>';
    }
    var by={},order=[];
    rows.forEach(function(r,i){r.n=i;if(!by[r.v.c]){by[r.v.c]=[];order.push(r.v.c);}by[r.v.c].push(r);});
    order.sort(function(a,b){return a-b;}); // data.talents はグループ順
    var body=order.map(function(c){
      var t=data.talents[c],lanes=[],bars='';
      by[c].sort(function(a,b){return a.s-b.s;}).forEach(function(r){
        var s=Math.max(r.s,lo),e=Math.min(r.e,hi),k=0;
        while(k<lanes.length&&lanes[k]>s)k++;
        lanes[k]=e;
        bars+='<a class="gbar'+(r.carry?' carry':'')+'" data-n="'+r.n+'" href="'+url(r.v)+'" target="_blank" rel="noopener" style="left:'+pct(s)+'%;width:'+
          Math.max(pct(e)-pct(s),0.5)+'%;top:'+(k*28+3)+'px" aria-label="'+esc(t.name+' '+range(r)+' '+r.v.t)+'"><span>'+esc(r.v.t)+'</span></a>';
      });
      return '<div class="grow"><div class="gname"><a href="'+root+'talents/'+encodeURIComponent(t.id)+'/index.html">'+esc(t.name)+'</a></div>'+
        '<div class="gtrack" style="height:'+(lanes.length*28+4)+'px">'+grid+bars+'<i class="gcur" hidden></i></div></div>';
    }).join('');
    box.innerHTML='<div class="gin" style="--hours:'+(span/60)+'"><div class="grow ghead"><div class="gname">タレント</div><div class="gtrack gaxis">'+hours+'<i class="gcur" hidden></i></div></div>'+body+'</div>';
    listing();
  }

  function listing(){
    var rows=state?state.rows:[];
    var shown=cursor===null?rows.filter(function(r){return !r.carry;}):rows.filter(function(r){return r.s<=cursor&&cursor<r.e;});
    shown=shown.slice().sort(function(a,b){return a.s-b.s;});
    var people={};shown.forEach(function(r){people[r.v.c]=1;});
    cnt.textContent=(cursor===null?'この日に始まった配信 ':clock(cursor)+' に配信中 ')+Object.keys(people).length+'人 ・ '+shown.length+'本';
    label.textContent=cursor===null?'指定なし':clock(cursor);
    reset.disabled=cursor===null;
    if(cursor!==null)slider.value=cursor;else if(state)slider.value=state.lo;
    Array.prototype.forEach.call(box.querySelectorAll('.gcur'),function(el){
      el.hidden=cursor===null;
      if(cursor!==null)el.style.left=(cursor-state.lo)/(state.hi-state.lo)*100+'%';
    });
    Array.prototype.forEach.call(box.querySelectorAll('.gbar'),function(el){
      var r=rows[el.getAttribute('data-n')];
      el.classList.toggle('off',cursor!==null&&!(r.s<=cursor&&cursor<r.e));
    });
    list.innerHTML=shown.map(function(r){
      var t=data.talents[r.v.c];
      return '<li class="item"><a href="'+url(r.v)+'" target="_blank" rel="noopener"><img src="https://i.ytimg.com/vi/'+encodeURIComponent(r.v.i)+
        '/mqdefault.jpg" alt="" loading="lazy" width="192" height="108"></a><div><a class="t" href="'+url(r.v)+'" target="_blank" rel="noopener">'+esc(r.v.t)+
        '</a><div class="m"><a href="'+root+'talents/'+encodeURIComponent(t.id)+'/index.html">'+esc(t.name)+'</a> ・ '+range(r)+'</div></div></li>';
    }).join('');
  }

  function showTip(el,x,y){
    var r=state.rows[el.getAttribute('data-n')];
    tip.innerHTML='<b>'+esc(data.talents[r.v.c].name)+'</b><br>'+range(r)+'<br>'+esc(r.v.t);
    tip.hidden=false;
    var w=tip.offsetWidth,h=tip.offsetHeight;
    tip.style.left=Math.max(8,Math.min(x+12,window.innerWidth-w-8))+'px';
    tip.style.top=(y+16+h>window.innerHeight?y-h-12:y+16)+'px';
  }
  box.addEventListener('pointermove',function(e){
    var el=e.target.closest('.gbar');
    if(el&&e.pointerType==='mouse')showTip(el,e.clientX,e.clientY);else tip.hidden=true;
  });
  box.addEventListener('pointerleave',function(){tip.hidden=true;});
  box.addEventListener('focusin',function(e){var el=e.target.closest('.gbar');if(el){var b=el.getBoundingClientRect();showTip(el,b.left,b.bottom);}});
  box.addEventListener('focusout',function(){tip.hidden=true;});
  box.addEventListener('scroll',function(){tip.hidden=true;});
  // 時刻の見出しや空いている所を押すと、その時刻に線を引く
  box.addEventListener('click',function(e){
    if(e.target.closest('a'))return;
    var tr=e.target.closest('.gtrack');if(!tr)return;
    var b=tr.getBoundingClientRect();
    var m=state.lo+(e.clientX-b.left)/b.width*(state.hi-state.lo);
    cursor=Math.max(state.lo,Math.min(state.hi,Math.round(m/15)*15));
    listing();
  });
  slider.addEventListener('input',function(){cursor=Number(slider.value);listing();});
  reset.addEventListener('click',function(){cursor=null;listing();});

  function go(){cursor=null;try{history.replaceState(null,'','#d='+selD.value);}catch(e){}draw();box.scrollLeft=0;}
  selD.addEventListener('change',go);
  prev.addEventListener('click',function(){if(selD.selectedIndex>0){selD.selectedIndex--;go();}});
  next.addEventListener('click',function(){if(selD.selectedIndex<selD.options.length-1){selD.selectedIndex++;go();}});
  regBar.addEventListener('click',function(e){
    var b=e.target.closest('.chip');if(!b)return;
    Array.prototype.forEach.call(regBar.querySelectorAll('.chip'),function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});
    region=b.getAttribute('data-group');draw();
  });
  function fromHash(){
    var m=location.hash.match(/^#d=(\d{4}-\d\d-\d\d)$/);
    if(m){selD.value=m[1];if(selD.selectedIndex<0)selD.selectedIndex=0;}
  }
  window.addEventListener('hashchange',function(){fromHash();cursor=null;draw();});
  fromHash();
  draw();
})();
