import type { ReactNode } from "react";
import { PageHeader, Panel } from "./ui";

type Section = { id: string; title: string; summary: string; body: ReactNode };

const Terms = ({ rows }: { rows: [string, ReactNode][] }) => (
  <dl className="help-terms">
    {rows.map(([term, text]) => (
      <div key={term}>
        <dt>{term}</dt>
        <dd>{text}</dd>
      </div>
    ))}
  </dl>
);

const Table = ({ head, rows }: { head: string[]; rows: (string | number)[][] }) => (
  <div className="tbl-wrap">
    <table className="tbl">
      <thead>
        <tr>
          {head.map((h) => (
            <th key={h}>{h}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row[0]}>
            {row.map((cell, i) => (
              <td key={i}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

const sections: Section[] = [
  {
    id: "getting-started",
    title: "Getting started",
    summary: "What Requirements Studio does and the order to work in.",
    body: (
      <>
        <p>
          Requirements Studio turns documents, spreadsheets, recordings and written notes into
          structured requirements. Each requirement points back to the passage it came from, and a
          person reviews it before it is approved.
        </p>
        <h3>The workflow</h3>
        <ol>
          <li>Create a project and add at least one feature and one release.</li>
          <li>Add your source material in Generate Requirements.</li>
          <li>Generate, and wait for the analysis to reach Ready for review.</li>
          <li>Review each requirement against its evidence, then approve, reject or rewrite it.</li>
          <li>Find finished work in Approved Requirements and past runs in Analysis History.</li>
        </ol>
        <h3>Signing in</h3>
        <p>
          Sign in with your email and password, or with Google where it is offered. If the workspace
          allows registration, signing in with Google for the first time creates your account.
        </p>
      </>
    ),
  },
  {
    id: "screens",
    title: "Finding your way around",
    summary: "What each screen in the navigation is for.",
    body: (
      <Terms
        rows={[
          [
            "Control Center",
            "Workspace totals, quick actions, items waiting for review and projects that still need setup.",
          ],
          ["Projects", "Create and manage projects, features and releases."],
          [
            "Generate Requirements",
            "Choose the context, add sources and start an analysis.",
          ],
          ["Review Requirements", "Check, change and decide on the requirements of an analysis."],
          ["Approved Requirements", "A read-only list of a project's approved requirements."],
          [
            "Rejected Requirements",
            "A read-only list of rejected requirements with the reason for each.",
          ],
          ["Analysis History", "Every analysis run, with its sources, outcome and usage."],
          ["Settings", "The AI provider, model and speech recognition options."],
          [
            "Account & Security",
            "How you sign in and which providers are linked. Open it from your account menu.",
          ],
        ]}
      />
    ),
  },
  {
    id: "projects",
    title: "Projects, features and releases",
    summary: "The context every requirement is saved under.",
    body: (
      <>
        <p>
          A project owns its features and releases. Every analysis needs one of each, and its
          requirements are saved under that combination.
        </p>
        <h3>Set up a project</h3>
        <ol>
          <li>In Projects, choose Create New Project and give it a name and description.</li>
          <li>Open the project and add a feature, for example an area of the product.</li>
          <li>Add a release, for example the version or milestone you are planning.</li>
        </ol>
        <h3>Naming rules</h3>
        <ul>
          <li>Project names must be unique.</li>
          <li>Feature and release names must be unique within their project.</li>
          <li>Descriptions are limited to 4,000 characters.</li>
        </ul>
      </>
    ),
  },
  {
    id: "sources",
    title: "Adding sources",
    summary: "Accepted material, limits and how to record.",
    body: (
      <>
        <h3>Accepted formats</h3>
        <Table
          head={["Source", "File types", "Notes"]}
          rows={[
            ["Word", ".docx", "Password-protected files are not supported."],
            ["Excel", ".xlsx, .xls, .csv", "CSV files must be saved as UTF-8."],
            ["Audio", ".mp3, .wav, .m4a, .webm, .ogg", "Up to one hour per recording."],
            ["Video", ".mp4, .mov, .mkv, .webm", "Only spoken audio is read. Up to one hour."],
            ["Voice recording", "Recorded in the page", "Stops automatically after 60 minutes."],
            ["Written context", "Typed or pasted", "Up to 120,000 characters."],
          ]}
        />
        <h3>Upload limits</h3>
        <p>
          The defaults are 10 files per analysis, 100 MB per file and 250 MB in total. Your
          administrator can change them; the current values are shown in AI-Assisted Setup.
        </p>
        <h3>Using the source queue</h3>
        <ul>
          <li>
            When a file could be read more than one way, such as a .webm file, pick the right type
            under Treat as.
          </li>
          <li>You can play back a voice recording or remove any source before you generate.</li>
          <li>You can combine several files, a recording and written context in one analysis.</li>
        </ul>
        <h3>Tips for better results</h3>
        <ul>
          <li>Say who needs something, what they need and why.</li>
          <li>Include limits, validation rules, error cases and exact numbers.</li>
          <li>Remove material that is out of scope, so it is not turned into requirements.</li>
        </ul>
      </>
    ),
  },
  {
    id: "generating",
    title: "Generating requirements",
    summary: "What happens after you start an analysis.",
    body: (
      <>
        <p>
          Select the project, feature and release, add your sources and start the analysis. It runs
          on the server, so you can leave the page and come back.
        </p>
        <h3>Processing stages</h3>
        <Terms
          rows={[
            ["Queued", "The analysis is waiting for its turn."],
            [
              "Extracting sources",
              "Text is read from files and recordings are transcribed on the server.",
            ],
            ["Analyzing context", "The model identifies requirements in the extracted text."],
            ["Consolidating requirements", "Overlapping results are combined."],
            [
              "Evaluating context alignment",
              "Each requirement is scored against its evidence and for readiness.",
            ],
            ["Saving requirements", "Records receive their IDs."],
            ["Ready for review", "Open Review requirements to continue."],
          ]}
        />
        <h3>How related passages are used</h3>
        <p>
          While working on one requirement, the system can look up related passages from the same
          analysis to confirm details and spot contradictions. It never reads another project or
          analysis for this.
        </p>
        <h3>If an analysis fails</h3>
        <p>
          Read the message on the screen. Choose Edit sources and retry to correct the sources, or
          Check AI Settings if the provider could not be reached. An analysis also has request,
          token and cost limits; if one is reached, no further model calls are made for it.
        </p>
      </>
    ),
  },
  {
    id: "template",
    title: "What a requirement contains",
    summary: "The twelve sections of the requirement template.",
    body: (
      <>
        <Table
          head={["#", "Section", "Contents"]}
          rows={[
            [1, "Identification and metadata", "Product, module, type, priority, owners, source reference."],
            [2, "Business context", "Background, objective, scope, personas, assumptions."],
            [3, "User story", "As a, I want to, so that, and the trigger."],
            [4, "Preconditions and postconditions", "What must be true before and after."],
            [5, "Functional requirements", "Individual behaviours with priority and notes."],
            [6, "Workflow steps", "Actor actions and system responses."],
            [7, "Acceptance criteria", "Given, When and Then statements."],
            [8, "Dependencies and constraints", "What it relies on and what limits it."],
            [9, "Clarifications and open questions", "Gaps, ambiguities and questions."],
            [10, "Source evidence and traceability", "The quoted passages it came from."],
            [11, "Alignment assessment", "The score for the current version."],
            [12, "Revision history", "Earlier versions and decisions."],
          ]}
        />
        <p>
          Information the sources do not give is marked to be determined rather than invented. Older
          records may show only a description and acceptance criteria.
        </p>
      </>
    ),
  },
  {
    id: "reviewing",
    title: "Reviewing requirements",
    summary: "Statuses, actions, filters and clarifications.",
    body: (
      <>
        <h3>Where to start</h3>
        <p>
          In Review Requirements, select a project and an analysis session, then pick a requirement
          from the list.
        </p>
        <h3>Statuses</h3>
        <Terms
          rows={[
            ["Pending", "Waiting for a decision."],
            ["Approved", "Accepted and frozen. It cannot be rewritten, rejected or reevaluated."],
            ["Rejected", "Not accepted. The reason is kept with the record."],
          ]}
        />
        <h3>Actions</h3>
        <Terms
          rows={[
            ["Approve", "Accepts the current version and freezes it."],
            ["Reject", "Requires a written reason of up to 4,000 characters."],
            [
              "Rewrite",
              "Edit it yourself, or describe a change and let the model propose one. Nothing changes until you save. Saving creates a new version, returns it to pending and clears the alignment score.",
            ],
            ["Reevaluate", "Scores the current version again."],
            ["History", "Shows earlier versions and decisions."],
            ["Delete", "Permanently removes the requirement and its history."],
          ]}
        />
        <h3>Search, filter and sort</h3>
        <p>
          Search by ID, title or description. Filter by status or quality score range, and sort by
          most recently updated, lowest quality, highest quality or requirement ID.
        </p>
        <h3>Clarifications</h3>
        <p>
          A Needs clarification label means the record has open notes, for example a quotation that
          could not be matched to its source. Check them before approving.
        </p>
        <h3>A good review checklist</h3>
        <ol>
          <li>Does the source evidence actually say this?</li>
          <li>Is there only one way to read each statement?</li>
          <li>Can a tester decide pass or fail from every acceptance criterion?</li>
          <li>Are the open questions answered or accepted?</li>
        </ol>
      </>
    ),
  },
  {
    id: "scores",
    title: "Understanding the scores",
    summary: "Requirement quality and context alignment are separate measures.",
    body: (
      <>
        <p>
          Both scores are review aids produced with the help of a model. They are not proof that a
          requirement is correct, and they never approve it for you.
        </p>
        <h3>Requirement quality: is it ready for development?</h3>
        <Table
          head={["Dimension", "Points"]}
          rows={[
            ["Acceptance criteria quality", 20],
            ["Clarity", 15],
            ["Completeness", 15],
            ["Testability", 15],
            ["User story structure", 10],
            ["Positive and negative scenarios", 10],
            ["Business rules and validations", 5],
            ["Security and non-functional requirements", 5],
            ["Consistency", 5],
          ]}
        />
        <Table
          head={["Score", "Rating", "Meaning"]}
          rows={[
            ["90–100", "Excellent", "Clear, complete and testable."],
            ["75–89", "Good", "A few minor gaps."],
            ["60–74", "Average", "Understandable, but needs clarification."],
            ["40–59", "Poor", "Significant gaps."],
            ["1–39", "Very poor", "Vague or incomplete."],
          ]}
        />
        <p>
          A serious defect caps the score: a contradiction, an ambiguity that cannot be resolved or
          an untestable requirement limits it to 59, and unrelated behaviours bundled together limit
          it to 79.
        </p>
        <h3>Context alignment: does it match the sources?</h3>
        <Table
          head={["Component", "Points"]}
          rows={[
            ["Source grounding", 40],
            ["Semantic faithfulness", 30],
            ["Specificity", 20],
            ["Assumption independence", 10],
          ]}
        />
        <p>
          A score applies only to the version it was calculated for. After a rewrite, use
          Reevaluate.
        </p>
      </>
    ),
  },
  {
    id: "history",
    title: "Analysis history and usage",
    summary: "Past runs, their sources and what they used.",
    body: (
      <>
        <p>
          Choose a project in Analysis History to list its runs. You can search them, filter by
          status and open one to see its summary and sources.
        </p>
        <ul>
          <li>Requirement counts reflect the records that exist now.</li>
          <li>
            Tokens, requests, cost and duration reflect the original run. Some providers do not
            report all of them.
          </li>
        </ul>
      </>
    ),
  },
  {
    id: "deleting",
    title: "Deleting data",
    summary: "What each deletion removes. None of them can be undone.",
    body: (
      <>
        <Table
          head={["You delete", "What is removed", "Confirmation"]}
          rows={[
            ["A requirement", "The record and its revision history.", "Confirm in the dialog."],
            [
              "An analysis",
              "The run and all its requirements, including approved ones.",
              "Confirm in the dialog.",
            ],
            [
              "A project, feature or release",
              "It and every analysis, source and requirement under it.",
              "Type the project name.",
            ],
          ]}
        />
        <p>Wait for a running analysis to finish before deleting anything it belongs to.</p>
      </>
    ),
  },
  {
    id: "settings",
    title: "AI settings",
    summary: "Provider, model and speech recognition. Saving needs an administrator.",
    body: (
      <>
        <ol>
          <li>Choose the inference provider and model.</li>
          <li>
            Select Test Connection. It sends one short synthetic request, which a cloud provider may
            charge for.
          </li>
          <li>Select Save Configuration.</li>
        </ol>
        <p>
          Changes apply to new analyses only. Under Speech recognition you can set the beam size and
          silence filtering for transcription. Endpoints and API keys are configured on the server
          and are never shown in the browser.
        </p>
      </>
    ),
  },
  {
    id: "account",
    title: "Account and security",
    summary: "Passwords, linked providers and sessions.",
    body: (
      <ul>
        <li>
          Link or unlink Google in Account & Security. The provider account must use the same email
          address as your workspace account.
        </li>
        <li>By default a session lasts 8 hours.</li>
        <li>Repeated failed sign-ins are blocked for a while; by default 5 attempts, then 15 minutes.</li>
        <li>Self-service password reset is not available. Contact your administrator.</li>
      </ul>
    ),
  },
  {
    id: "privacy",
    title: "Data and privacy",
    summary: "Where your material goes.",
    body: (
      <ul>
        <li>Files are parsed and recordings are transcribed on the Requirements Studio server.</li>
        <li>
          With a cloud provider, extracted text is sent to that provider. Use synthetic or
          authorized data only.
        </li>
        <li>Records are stored in the workspace database.</li>
        <li>Do not put passwords, API keys or unnecessary personal data in your sources.</li>
      </ul>
    ),
  },
  {
    id: "troubleshooting",
    title: "Troubleshooting",
    summary: "Common messages and what to do.",
    body: (
      <Table
        head={["Problem", "What to do"]}
        rows={[
          ["Select a project, feature and release", "Choose all three. Add any that are missing in Projects."],
          ["No readable text or spoken words were found", "Check that the file has real text or audible speech."],
          ["File contents do not match the extension", "Save the file again in the correct format."],
          ["Upload size limit exceeded", "Remove files or split the material into several analyses."],
          ["Source exceeds the extracted text limit", "Split the document and submit the parts separately."],
          ["Media tools unavailable", "Ask your administrator to check FFmpeg on the server."],
          ["Requirement changed. Refresh and try again", "Someone saved a newer version. Refresh first."],
          ["Approved requirements are frozen", "Approved records cannot be changed."],
          ["A score shows as not evaluated", "Select the requirement and use Reevaluate."],
        ]}
      />
    ),
  },
  {
    id: "planned",
    title: "Planned features",
    summary: "Shown in the app but not available in this release.",
    body: (
      <ul>
        <li>Organization Structure, Users & Roles and Enterprise Integrations.</li>
        <li>Governance & AI Policies, and Security & Audit.</li>
        <li>Importing sources from connected systems and the AI recommended setup.</li>
      </ul>
    ),
  },
];

const jump = (id: string) =>
  document.getElementById("help-" + id)?.scrollIntoView?.({ behavior: "smooth" });

export function Help() {
  return (
    <>
      <PageHeader
        title="Help & documentation"
        description="How Requirements Studio turns project material into reviewable requirements."
      />
      <div className="stack-v help">
        <Panel title="Contents">
          <nav aria-label="Help contents">
            <ol className="help-toc">
              {sections.map((s) => (
                <li key={s.id}>
                  <button type="button" className="linkbtn" onClick={() => jump(s.id)}>
                    {s.title}
                  </button>
                </li>
              ))}
            </ol>
          </nav>
        </Panel>
        {sections.map((s, i) => (
          <Panel
            key={s.id}
            id={"help-" + s.id}
            title={`${i + 1}. ${s.title}`}
            description={s.summary}
          >
            <div className="help-body">
              {s.body}
              <button
                type="button"
                className="linkbtn help-top"
                onClick={() => window.scrollTo({ top: 0, behavior: "smooth" })}
              >
                Back to top
              </button>
            </div>
          </Panel>
        ))}
      </div>
    </>
  );
}
