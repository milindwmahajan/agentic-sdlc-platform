import React,{useEffect,useRef,useState} from 'react';
/** Supporting details stay mounted so collapsing never discards form edits. */
export function Disclosure({title,children,attention=false,defaultOpen=false}:{title:string;children:React.ReactNode;attention?:boolean;defaultOpen?:boolean}){
 const [open,setOpen]=useState(defaultOpen||attention);
 const ref=useRef<HTMLDetailsElement>(null);
 useEffect(()=>{if(attention)setOpen(true);},[attention]);
 return <details ref={ref} className="disclosure" open={open} onToggle={()=>setOpen(ref.current?.open??false)}><summary>{title}{attention&&<span className="badge attention">Needs attention</span>}</summary><div className="disclosure-body">{children}</div></details>;
}
