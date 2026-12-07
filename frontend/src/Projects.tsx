import {useEffect,useState} from "react";
import {api,errorMessage,json} from "./api";

export type Context={project_id:string,feature_id:string,release_id:string};
export const emptyContext:Context={project_id:"",feature_id:"",release_id:""};
type Kind="projects"|"features"|"releases";
type Entry={name:string,description:string,project_id:string,feature_id?:string,release_id?:string,counts?:Record<string,number>};
const kinds:Kind[]=["projects","features","releases"];
const keys={projects:"project_id",features:"feature_id",releases:"release_id"} as const;
const labels={projects:"Project",features:"Feature",releases:"Release"};
type Catalog=Record<Kind,Entry[]>;
const empty:Catalog={projects:[],features:[],releases:[]};

export function useCatalog(){
  const [catalog,setCatalog]=useState<Catalog>(empty);
  const [error,setError]=useState("");
  const [tick,setTick]=useState(0);
  useEffect(()=>{const refresh=()=>setTick(n=>n+1);window.addEventListener("catalog-changed",refresh);return ()=>window.removeEventListener("catalog-changed",refresh);},[]);
  useEffect(()=>{let live=true;
    Promise.all(kinds.map(k=>api<Entry[]>("/catalog/"+k))).then(rows=>{
      if(live){setCatalog({projects:rows[0],features:rows[1],releases:rows[2]});setError("");}
    }).catch(e=>{if(live)setError(errorMessage(e));});
    return ()=>{live=false};
  },[tick]);
  return {catalog,error,reload:()=>setTick(n=>n+1)};
}

export function ContextName({value,catalog}:{value:Partial<Context>,catalog:Catalog}){
  return <p className="muted">{kinds.map(k=>catalog[k].find(r=>r[keys[k]]===value[keys[k]])?.name||"Unmapped "+labels[k].toLowerCase()).join(" · ")}</p>;
}

export function ContextPicker({value,onChange,manage=false,create=false,disabled=false}:{value:Context,onChange:(v:Context)=>void,manage?:boolean,create?:boolean,disabled?:boolean}){
  const {catalog,error,reload}=useCatalog();
  const [editor,setEditor]=useState<{kind:Kind,id?:string,name:string,description:string}|null>(null);
  const [problem,setProblem]=useState("");
  const [saving,setSaving]=useState(false);
  async function save(){
    if(!editor)return;
    setSaving(true);setProblem("");
    try{
      const body={name:editor.name,description:editor.description};
      const row=await api<Entry>("/catalog/"+editor.kind+(editor.id?"/"+editor.id:""),json(editor.id?body:{...body,project_id:value.project_id||null},editor.id?"PUT":"POST"));
      if(!editor.id)onChange(editor.kind==="projects"?{...emptyContext,project_id:row.project_id}:{...value,[keys[editor.kind]]:row[keys[editor.kind]]});
      setEditor(null);reload();window.dispatchEvent(new Event("catalog-changed"));
    }catch(e){setProblem(errorMessage(e));}finally{setSaving(false);}
  }
  const project=catalog.projects.find(r=>r.project_id===value.project_id);
  return <section className={manage?"panel":""}>
    <fieldset disabled={disabled||saving}><div className="filters">
    {kinds.map(kind=>{const key=keys[kind];const rows=catalog[kind].filter(r=>kind==="projects"||r.project_id===value.project_id);
      const selected=rows.find(r=>r[key]===value[key]);
      return <div key={kind}><label>{labels[kind]}<select aria-label={"Select "+labels[kind]} value={value[key]} disabled={kind!=="projects"&&!value.project_id}
        onChange={e=>{setEditor(null);onChange(kind==="projects"?{...emptyContext,project_id:e.target.value}:{...value,[key]:e.target.value});}}>
        <option value="">{manage||create?"Select ":"All "}{labels[kind]}</option>{rows.map(r=><option key={r[key]} value={r[key]}>{r.name}</option>)}</select></label>
        {(manage||create)&&<button disabled={kind!=="projects"&&!value.project_id} onClick={()=>{setProblem("");setEditor({kind,name:"",description:""});}}>New {labels[kind].toLowerCase()}</button>}
        {manage&&selected&&<><button onClick={()=>{setProblem("");setEditor({kind,id:selected[key],name:selected.name,description:selected.description});}}>Edit {labels[kind].toLowerCase()}</button><p>{selected.description}</p></>}
      </div>;
    })}</div></fieldset>
    {(error||problem)&&<p role="alert" className="notice error">{error||problem}</p>}
    {manage&&!catalog.projects.length&&<p>Create a project to organize features, releases and requirements.</p>}
    {manage&&project?.counts&&<div className="counts">{Object.entries(project.counts).map(([k,n])=><span key={k}><b>{n}</b> {k}</span>)}</div>}
    {editor&&<form className="subsection" onSubmit={e=>{e.preventDefault();void save();}}><h3>{editor.id?"Edit":"New"} {labels[editor.kind].toLowerCase()}</h3>
      <label>Name<input required maxLength={240} value={editor.name} onChange={e=>setEditor({...editor,name:e.target.value})}/></label>
      <label>Description<textarea maxLength={4000} value={editor.description} onChange={e=>setEditor({...editor,description:e.target.value})}/></label>
      <div className="actions"><button className="primary" disabled={saving||!editor.name.trim()}>Save</button><button type="button" disabled={saving} onClick={()=>setEditor(null)}>Cancel</button></div></form>}
  </section>;
}

export function Projects(){
  const [value,setValue]=useState(emptyContext);
  return <><div className="page-heading"><h1>Projects</h1></div><ContextPicker value={value} onChange={setValue} manage/></>;
}
