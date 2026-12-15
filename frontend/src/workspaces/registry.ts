import type { RoleId } from "../access/model";
import { businessAnalyst } from "./business-analyst";
import { organizationSuperUser } from "./organization-super-user";
import { organizationUser } from "./organization-user";
import { portfolioOwner } from "./portfolio-owner";
import { projectMember } from "./project-member";
import { qcoeLeader } from "./qcoe-leader";
import { qualityEngineer } from "./quality-engineer";
import { reviewer } from "./reviewer";
import type { WorkspaceDef } from "./types";

/** The eight supported workspaces, in the order the server offers them. */
export const WORKSPACES: WorkspaceDef[] = [
  organizationSuperUser,
  organizationUser,
  portfolioOwner,
  qcoeLeader,
  businessAnalyst,
  qualityEngineer,
  reviewer,
  projectMember,
];

export const workspaceFor = (role: string | null | undefined): WorkspaceDef | undefined =>
  WORKSPACES.find((w) => w.role === (role as RoleId));
