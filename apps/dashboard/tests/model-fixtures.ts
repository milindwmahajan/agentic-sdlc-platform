export const roles=['planner','implementer','test_author','code_review','security_review'];
export const modelCatalog={roles,defaults:Object.fromEntries(roles.map(r=>[r,'first'])),options:[
  {id:'first',provider:'openai',model:'approved-model-a',available:true},
  {id:'second',provider:'openai',model:'approved-model-b',available:true},
  {id:'third',provider:'anthropic',model:'approved-claude',available:false}
]};
