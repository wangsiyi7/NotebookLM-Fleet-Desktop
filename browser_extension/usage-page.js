/* Only the paired extension worker can request a read on a dedicated home page.
 * No page data is sent back except the two labelled usage values and reset times. */
"use strict";
const FleetUsagePage = (() => {
  const SETTINGS = /^(?:settings|设置|設定|設置)$/i;
  const USAGE = /^(?:show (?:the )?(?:ai )?usage dialog|(?:ai )?usage(?: (?:&|and) limits)?|(?:显示|顯示|查看|打开|開啟)?[“「]?(?:AI )?(?:使用量|用量|使用情况|使用情況|使用状况)(?:(?:和|与|及|與)(?:使用)?(?:限额|上限|限制|限額|配额))?[”」]?(?:对话框|對話方塊)?)$/i;
  const ACCOUNT = /^Google\s*(?:Account|帐户|账号|帐号|账户|帳號|帳戶|账号信息)\s*[:：]/i;
  const EMAIL = /[a-z0-9_%+-]+(?:\.[a-z0-9_%+-]+)*@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}/gi;
  const CURRENT = /(?:current\s+(?:(?:gemini\s+notebook|notebooklm)\s+)?(?:ai\s+)?usage|(?:current|rolling|last)\s+5[\s-]*hours?(?:\s+usage)?|(?:当前|目前|當前)(?:的)?\s*(?:(?:Gemini\s+Notebook|NotebookLM)\s*)?(?:的\s*)?(?:AI\s*(?:的\s*)?)?(?:使用量|使用情况|使用情況|用量|使用状况)|(?:最近|过去|每)?\s*5\s*(?:小时|小時)(?:的)?(?:用量|使用量|限额|上限))/i;
  const WEEK = /(?:weekly\s+(?:limit|usage)|(?:每周|本周|每週|本週|一周|一週|周度)(?:的)?(?:使用量|使用|用量)?(?:限额|上限|限制|限額|配额|用量|使用量))/i;
  const normal = value => String(value || "").normalize("NFKC").replace(/[\u200b-\u200f\u202a-\u202e\u2066-\u2069]/g, "").replace(/\s+/g, " ").trim();
  const failure = reason => ({ok:false,reason});

  function pageMatches(address,slot) {
    if (!Number.isInteger(slot) || slot<0 || slot>15) return false;
    let url;
    try { url = new URL(address); } catch { return false; }
    if (url.protocol!=="https:" || url.port || url.username || url.password ||
        !["notebook.google.com","notebooklm.google.com"].includes(url.hostname)) return false;
    if (url.pathname!=="/" && url.pathname!=="/u/"+slot+"/" && url.pathname!=="/u/"+slot) return false;
    const values=url.searchParams.getAll("authuser");
    return values.length===0 || (values.length===1 && values[0]===String(slot));
  }

  function identity(labels,expected) {
    if (typeof expected!=="string" || expected.length>254) return "identity_mismatch";
    const emails = new Set();
    for (const value of labels) {
      const label=normal(value);
      if (!ACCOUNT.test(label)) continue;
      for (const email of label.match(EMAIL)||[]) emails.add(email.toLowerCase());
    }
    if (emails.size>1) return "ambiguous";
    if (!emails.size) return "unavailable";
    return emails.has(expected.trim().toLowerCase()) ? "ok" : "identity_mismatch";
  }

  // Parse only directional percentages. Unlabelled values could mean remaining
  // or used, so never infer a direction from the progress bar or button text.
  function percent(section) {
    const values=[];
    const re=/(?<![\w.,+-])(?:(已使用|已用|已消耗|剩余|剩餘|还剩|還剩|已用掉|used|remaining)\s*:?\s*)?(\d{1,3}(?:\.\d+)?)\s*%\s*(used\b|remaining\b|left\b|已使用|已用|剩余|剩餘)?/gi;
    for(const match of section.matchAll(re)) {
      const direction=match[1]||match[3];
      const n=Number(match[2]);
      if(!direction || n>100 || (match[1]&&match[3]))return {error:"unsupported"};
      const remaining=/^(?:remaining|left|剩余|剩餘|还剩|還剩)$/i.test(direction);
      values.push(remaining ? Number((100-n).toFixed(8)) : n);
    }
    if(values.length!==1) return {error:values.length?"ambiguous":"unavailable"};
    return {value:values[0]};
  }

  // Allow only dates and clock text, never a free-form sentence from the page.
  function reset(section) {
    const date=String.raw`(?:\d{1,2}\s*月\s*\d{1,2}\s*[日号號]?|\d{1,2}[/.]\d{1,2}|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+\d{1,2}|\d{1,2}\s+(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|明天|今天|明日|今日|tomorrow|today)`;
    const clock=String.raw`(?:上午|下午|凌晨|晚上|中午)?\s*(?:[01]?\d|2[0-3]):[0-5]\d(?:\s*[ap]\.?m\.?)?`;
    const moment="(?:"+date+"[, ]*)?(?:at\\s*)?"+clock;
    const re=new RegExp("(?:\\bresets?\\s+(?:on\\s+)?|(?:将于|將於|将|将在|將在|于|於|在)?\\s*(?:重置时间|重設時間|重置|重设|重設|刷新时间|刷新)\\s*:?\\s*)"+moment+"|(?:将于|將於|将在|將在|于|於|在)?\\s*"+moment+"\\s*(?:重置|重设|重設|刷新)","gi");
    const hits=section.match(re)||[];
    return hits.length===1 ? hits[0].trim().slice(0,64) : "";
  }

  function parseUsage(text) {
    const clean=normal(text);
    if(!clean || clean.length>5000)return failure("unavailable");
    const five=clean.split(CURRENT),week=clean.split(WEEK);
    if(five.length>2 || week.length>2)return failure("ambiguous");
    if(five.length!==2 || week.length!==2)return failure("unsupported");
    const halves=five[1].split(WEEK);
    if(halves.length!==2)return failure("unsupported");
    const first=halves[0],second=halves[1].split(/(?:\bupgrade\b|升级|升級)/i)[0];
    const a=percent(first),b=percent(second);
    if(a.error||b.error)return failure(a.error||b.error);
    return {ok:true, five_used:a.value,weekly_used:b.value,five_reset:reset(first),weekly_reset:reset(second)};
  }

  function visible(element,covered=false) {
    if(!element.isConnected || element.closest(covered?'[hidden]':'[hidden],[inert],[aria-hidden="true"]'))return false;
    const css=getComputedStyle(element);
    return css.display!=="none" && css.visibility==="visible" && css.opacity!=="0" &&
      Array.from(element.getClientRects()).some(rect=>rect.width>0&&rect.height>0);
  }
  function controls(selector,pattern) {
    return [...document.querySelectorAll(selector)].filter(el=>{
      if(el.matches(':disabled,[aria-disabled="true"]'))return false;
      const label=el.getAttribute("aria-label")||el.getAttribute("title")||el.innerText;
      return pattern.test(normal(label)) && visible(el);
    });
  }
  function currentAccount(email,anchors,covered) {
    // A Material overlay can mark the host page aria-hidden or inert. Only
    // recheck a covered control if we already verified it before opening it.
    const buttons=document.querySelectorAll('button[aria-label], [role="button"][aria-label], a[aria-label]');
    const labels=[];
    for(const element of buttons){
      const label=element.getAttribute("aria-label");
      if(!ACCOUNT.test(normal(label)) || !visible(element,covered&&anchors.has(element)))continue;
      labels.push(label);
      if(!covered && identity([label],email)==="ok")anchors.add(element);
    }
    return identity(labels,email);
  }
  function usageDialogs() {
    return [...document.querySelectorAll('[role="dialog"],dialog[open],mat-dialog-container')].filter(dialog=>{
      if (!visible(dialog) || dialog.querySelector('[role="dialog"],dialog[open]'))return false;
      const title=normal(dialog.querySelector('#dialog-title,[mat-dialog-title],h1,h2,[role="heading"]')?.innerText||dialog.getAttribute("aria-label"));
      return /^(?:gemini\s+notebook|notebooklm)?\s*(?:的\s*)?(?:AI\s*(?:的\s*)?)?(?:usage\s*(?:&|and)\s*limits|用量|使用量|使用情况|使用情況|使用状况)(?:\s*(?:与|和|及|與)\s*(?:使用)?(?:限制|上限|限额|限額|配额))?$/i.test(title);
    });
  }

  async function observe(email,slot) {
    const end=Date.now()+18000, anchors=new WeakSet();
    let state="settings",phase="identity",last="timeout",sample=null,firstSeen=0;
    do {
      if(!pageMatches(location.href,slot)) return failure("wrong_page");
      const who=currentAccount(email,anchors,state!=="settings");
      if(who==="ambiguous" || who==="identity_mismatch")return failure(who);
      if(who==="ok") {
        phase=state;
        const dialogs=usageDialogs();
        if(dialogs.length>1)return failure("ambiguous");
        if(dialogs.length===1){
          phase="numbers";
          const data=parseUsage(dialogs[0].innerText);
          if(data.ok){
            const pair=[data.five_used,data.weekly_used].join(",");
            if(pair!==sample){sample=pair;firstSeen=Date.now();}
            if((data.five_reset&&data.weekly_reset)||Date.now()-firstSeen>=4500)return data;
          } else {last=data.reason;}
        } else if (state!=="reading") {
          const menu=controls('[role="menuitem"],button[mat-menu-item],.mat-mdc-menu-item',USAGE);
          if(menu.length>1)return failure("ambiguous");
          if(menu.length===1){
            state="reading";menu[0].click();
          }else if(state==="settings"){
            const options=controls('button[aria-label],button[title],[role="button"][aria-label],header button,[role="banner"] button,button[aria-haspopup="menu"]',SETTINGS);
            if(options.length>1)return failure("ambiguous");
            if(options.length===1){state="menu";options[0].click();}
          }
        }
      } else if(controls('a[href*="accounts.google.com"],button[aria-label]',/^(?:sign in|log in|登录|登入)$/i).length) {
        return failure("signed_out");
      }
      await new Promise(resolve=>setTimeout(resolve,250));
    } while(Date.now()<end);
    return {...failure(last),phase};
  }

  let running=null;
  function onMessage(msg,sender,sendResponse) {
    if(!msg || msg.type!=="fleet.usage.read" || !sender ||
        sender.id!==chrome.runtime.id || window.top!==window) return;
    const trustedSender = sender.tab==null || (typeof sender.url==="string" &&
      ["chrome-extension://","extension://"].some(scheme=>sender.url.split(/[?#]/)[0]===scheme+chrome.runtime.id+"/popup.html"));
    if (!trustedSender) return;
    if(!pageMatches(location.href,msg.slot)) {sendResponse(failure("wrong_page"));return;}
    if(typeof msg.email!=="string" || msg.email.length>254 ||
        msg.email.match(EMAIL)?.[0]!==msg.email){sendResponse(failure("identity_mismatch"));return;}
    const key=msg.slot+"|"+msg.email.toLowerCase();
    if(running && running.key!==key){sendResponse(failure("ambiguous"));return;}
    if(!running){
      const work=observe(msg.email,msg.slot).catch(()=>failure("unavailable"));
      running={key,work};
      work.finally(()=>{running=null;});
    }
    running.work.then(sendResponse).catch(()=>{});
    return true;
  }
  if(typeof chrome!=="undefined" && chrome.runtime?.onMessage && window.top===window)
    chrome.runtime.onMessage.addListener(onMessage);
  return {pageMatches,identity,parseUsage};
})();
