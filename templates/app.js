(function(){
  var d=document;
  function each(list,fn){Array.prototype.forEach.call(list,fn);}

  var mb=d.getElementById('menu-toggle'),nv=d.getElementById('site-nav');
  if(mb&&nv){
    var setMenu=function(o){nv.classList.toggle('open',o);mb.setAttribute('aria-expanded',o?'true':'false');mb.setAttribute('aria-label',o?'メニューを閉じる':'メニューを開く');};
    mb.addEventListener('click',function(){setMenu(!nv.classList.contains('open'));});
    d.addEventListener('keydown',function(e){if(e.key==='Escape')setMenu(false);});
  }
  var btn=d.getElementById('theme-toggle');
  if(btn){btn.addEventListener('click',function(){
    var cur=d.documentElement.getAttribute('data-theme');
    if(!cur){cur=(window.matchMedia&&matchMedia('(prefers-color-scheme: dark)').matches)?'dark':'light';}
    var next=cur==='dark'?'light':'dark';
    d.documentElement.setAttribute('data-theme',next);
    try{localStorage.setItem('theme',next)}catch(e){}
  });}

  // 非公開・削除になった動画のサムネイル（YouTube は幅120の代替画像を返す）
  function gone(img){img.classList.add('gone');img.title='現在は視聴できない場合があります';}
  function check(img){if(img.tagName==='IMG'&&img.src.indexOf('i.ytimg.com')>=0&&img.complete&&img.naturalWidth<=120)gone(img);}
  d.addEventListener('load',function(e){check(e.target);},true);
  d.addEventListener('error',function(e){if(e.target.tagName==='IMG')gone(e.target);},true);
  each(d.images,check);

  function hasG(groups,g){return g==='all'||(' '+groups+' ').indexOf(' '+g+' ')>=0;}
  function bindChips(bar,fn){
    bar.addEventListener('click',function(e){
      var b=e.target.closest('.chip');if(!b)return;
      each(bar.querySelectorAll('.chip'),function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});
      fn(b.getAttribute('data-group'));
    });
  }
  function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}

  // 企画ページの配信一覧（データは <script> で読み込む）
  var list=d.getElementById('vlist'),data=window.EVENT_DATA;
  if(list&&data){
    var selT=d.getElementById('f-talent'),selD=d.getElementById('f-day'),selS=d.getElementById('f-sort'),
        regBar=d.getElementById('f-region'),cnt=d.getElementById('f-count'),region='all';
    var render=function(){
      var rows=data.videos.filter(function(v){
        var t=data.talents[v.c];
        return (selT.value==='all'||t.id===selT.value)&&(selD.value==='all'||v.d.indexOf(selD.value)===0)&&hasG(t.groups,region);
      });
      rows.sort(function(a,b){return selS.value==='old'?a.ts-b.ts:b.ts-a.ts;});
      list.innerHTML=rows.map(function(v){
        var t=data.talents[v.c],url='https://www.youtube.com/watch?v='+encodeURIComponent(v.i);
        return '<li class="item"><a href="'+url+'" target="_blank" rel="noopener"><img src="https://i.ytimg.com/vi/'+encodeURIComponent(v.i)+
          '/mqdefault.jpg" alt="" loading="lazy" width="192" height="108"></a><div><a class="t" href="'+url+'" target="_blank" rel="noopener">'+esc(v.t)+
          '</a><div class="m"><a href="../../talents/'+encodeURIComponent(t.id)+'/index.html">'+esc(t.name)+'</a> ・ '+v.d+' '+v.h+
          (v.p?' <span class="prep">準備</span>':'')+'</div></div></li>';
      }).join('');
      cnt.textContent=rows.length+'件を表示（日時は日本時間）';
    };
    // タレントページからは #t=チャンネルID で絞り込んで開く
    var pre=location.hash.match(/^#t=(.+)$/);
    if(pre){selT.value=decodeURIComponent(pre[1]);if(!selT.value)selT.value='all';}
    selT.addEventListener('change',render);
    selD.addEventListener('change',render);
    selS.addEventListener('change',render);
    bindChips(regBar,function(g){region=g;render();});
    render();
  }

  each(d.querySelectorAll('select[data-jump]'),function(s){
    s.addEventListener('change',function(){if(s.value)location.href=s.value;});
  });

  // 参加表: 本数と合計時間の切り替え、並べ替え
  var mxTable=d.getElementById('mx-table'),mxMode=d.getElementById('mx-mode'),mxSort=d.getElementById('mx-sort');
  function pressOne(bar,b){each(bar.querySelectorAll('.chip'),function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});}
  if(mxTable&&mxMode){
    mxMode.addEventListener('click',function(e){
      var b=e.target.closest('.chip');if(!b)return;
      pressOne(mxMode,b);mxTable.classList.toggle('mode-h',b.getAttribute('data-mode')==='h');
    });
  }
  if(mxTable&&mxSort){
    mxSort.addEventListener('click',function(e){
      var b=e.target.closest('.chip');if(!b)return;
      pressOne(mxSort,b);
      var key=b.getAttribute('data-sort'),body=d.getElementById('mx-body');
      var rows=Array.prototype.slice.call(body.rows);
      rows.sort(function(x,y){
        var a=Number(x.getAttribute('data-'+key)),c=Number(y.getAttribute('data-'+key));
        return key==='m'?c-a||Number(x.getAttribute('data-i'))-Number(y.getAttribute('data-i')):a-c;
      });
      rows.forEach(function(r){body.appendChild(r);});
    });
  }

  // 企画タイムラインと参加表のグループ絞り込み
  each(d.querySelectorAll('[data-filter-rows]'),function(bar){
    var body=d.getElementById(bar.getAttribute('data-filter-rows'));
    if(!body)return;
    bindChips(bar,function(g){
      each(body.rows,function(r){r.hidden=!hasG(r.getAttribute('data-group'),g);});
    });
  });
})();
