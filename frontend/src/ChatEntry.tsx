import React from 'react';

export default function ChatEntry({securityKey,reportTaskId}:{securityKey?:string;reportTaskId?:string}){
  return <button className="chat-entry" onClick={()=>{
    localStorage.setItem('stock-chat-target',securityKey||'@portfolio');
    if(reportTaskId)localStorage.setItem('stock-chat-report',reportTaskId);
    else localStorage.removeItem('stock-chat-report');
    window.dispatchEvent(new CustomEvent('stock-chat-navigate'));
  }}>{securityKey?'追问这只证券':'进入组合对话'}</button>
}
