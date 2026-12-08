import React from 'react';
export type Delivery = {priority:string;sequence:number;status:string;group?:string;blockers:string[];next_up?:boolean;next_in_sequence?:boolean;can_start?:boolean;run_id?:string;revision:number};
export function TicketBadges({delivery}:{delivery?:Delivery|null}) {
 if(!delivery)return null;
 return <span className="ticket-badges"><span className={`badge priority-${delivery.priority}`}>{delivery.priority} priority</span><span className="badge">Order {delivery.sequence}</span>
 {delivery.status==='merged'?<span className="badge success">Merged ✓</span>:delivery.next_up?<span className="badge success">Ready · NEXT UP</span>:delivery.next_in_sequence?<span className="badge attention">Unblocked · Next in Sequence · Approval required</span>:delivery.can_start?<span className="badge success">Ready</span>:null}
 {delivery.blockers.map(b=><span className="badge attention badge-blocker" title={b} key={b}>Blocked by {b}</span>)}</span>;
}
