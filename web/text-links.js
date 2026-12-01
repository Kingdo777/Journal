export function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

const addressPattern=/(?<![\w@./-])(?:https?:\/\/|www\.)(?:(?![,;](?:https?:\/\/|www\.))[^\s\x00-\x1f\x7f<>"`\\，。；、！？：“”‘’（）【】《》])+/gi;
const bracketPairs={'(':')','[':']','{':'}'};

function addressText(candidate) {
  // Keep balanced brackets in paths and IPv6 hosts, but leave enclosing prose outside the link.
  const balance={')':0,']':0,'}':0};
  for(const char of candidate){
    if(bracketPairs[char])balance[bracketPairs[char]]++;
    else if(char in balance)balance[char]--;
  }
  let end=candidate.length;
  while(end){
    const last=candidate[end-1];
    if(balance[last]<0)balance[last]++;
    else if(!/[.,;:!?'…]/.test(last))break;
    end--;
  }
  return candidate.slice(0,end);
}

export function linkifyText(value) {
  const text=String(value ?? '');
  let html='', cursor=0;
  for(const match of text.matchAll(addressPattern)){
    const label=addressText(match[0]);
    let url;
    try {
      url=new URL(/^www\./i.test(label)?'https://'+label:label);
    } catch {continue;}
    if(!['http:','https:'].includes(url.protocol) || !url.hostname)continue;
    html+=escapeHTML(text.slice(cursor,match.index))+
      '<a class="journal-url" href="'+escapeHTML(url.href)+'" target="_blank" rel="noopener noreferrer">'+escapeHTML(label)+'</a>';
    cursor=match.index+label.length;
  }
  return html+escapeHTML(text.slice(cursor));
}
