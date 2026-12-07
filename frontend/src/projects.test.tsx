import {useState} from "react";
import {afterEach,expect,it,vi} from "vitest";
import {cleanup,fireEvent,render,screen,waitFor} from "@testing-library/react";
import {ContextPicker,emptyContext} from "./Projects";

afterEach(()=>{cleanup();vi.unstubAllGlobals();});
const rows={
  projects:[{project_id:"p",name:"Hospital",description:"",counts:{total:5,approved:2}},{project_id:"q",name:"Library"}],
  features:[{project_id:"p",feature_id:"f",name:"Patients"},{project_id:"q",feature_id:"g",name:"Loans"}],
  releases:[{project_id:"p",release_id:"r",name:"v1"},{project_id:"q",release_id:"s",name:"v2"}]
};
function Harness(){const [value,setValue]=useState(emptyContext);return <ContextPicker value={value} onChange={setValue} manage/>;}
it("scopes child selectors and clears them when the project changes",async()=>{
  vi.stubGlobal("fetch",vi.fn(async(url:string)=>Response.json(rows[url.split("/").pop() as keyof typeof rows])));
  render(<Harness/>);
  await screen.findByRole("option",{name:"Hospital"});
  fireEvent.change(screen.getByLabelText("Select Project"),{target:{value:"p"}});
  expect(screen.queryByRole("option",{name:"Loans"})).toBeNull();
  fireEvent.change(screen.getByLabelText("Select Feature"),{target:{value:"f"}});
  fireEvent.change(screen.getByLabelText("Select Release"),{target:{value:"r"}});
  fireEvent.change(screen.getByLabelText("Select Project"),{target:{value:"q"}});
  expect((screen.getByLabelText("Select Feature") as HTMLSelectElement).value).toBe("");
  expect((screen.getByLabelText("Select Release") as HTMLSelectElement).value).toBe("");
  expect(screen.queryByRole("option",{name:"Patients"})).toBeNull();
});
it("creates metadata and reports duplicate errors",async()=>{
  const fetcher=vi.fn(async(url:string,options?:RequestInit)=>{
    if(options?.method==="POST")return Response.json({detail:"This name already exists."},{status:409});
    return Response.json(rows[url.split("/").pop() as keyof typeof rows]);
  });
  vi.stubGlobal("fetch",fetcher);
  render(<Harness/>);
  fireEvent.click(screen.getByRole("button",{name:"New project"}));
  fireEvent.change(screen.getByLabelText("Name"),{target:{value:"Hospital"}});
  fireEvent.click(screen.getByRole("button",{name:"Save"}));
  await waitFor(()=>expect(screen.getByRole("alert").textContent).toContain("already exists"));
});
