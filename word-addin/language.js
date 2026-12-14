(() => {
  const labels = {
    "后端地址":"Server address","用户名":"Username","密码":"Password",
    "连接并登录":"Connect and sign in","审查当前文档":"Review current document","插入标准条款":"Insert standard clause","复制审批要点":"Copy approval summary",
    "业务初筛":"Initial review","法务专家":"Detailed legal review","一般国内":"General","含商业秘密":"Trade secrets","涉密":"Restricted","海外敏感":"Sensitive cross-border",
    "ClauseLens 合同审查":"ClauseLens Contract Review","审查结果":"Review results","标准条款":"Standard clauses"
  };
  const toggle=document.getElementById("ui-language");
  if (!toggle) return;
  let en=false;
  const originals=new Map();
  for(const el of document.querySelectorAll("label,button,option,h1,h2,h3,strong")){
    if(el===toggle||el.firstElementChild||!labels[el.textContent.trim()])continue;
    originals.set(el,el.textContent.trim());
  }
  toggle.addEventListener("click",()=>{
    en=!en; document.documentElement.lang=en?"en":"zh-CN";
    toggle.textContent=en?"简体中文":"English";
    toggle.setAttribute("aria-label",en?"切换为简体中文":"Switch interface to English");
    originals.forEach((text,el)=>{el.textContent=en?labels[text]:text;});
  });
})();
