/**
 * Official PF and ESIC destinations from the requirements document (v2.0, §20 and §44),
 * split into what employees use and what the employer / HR team uses.
 *
 * Government portals move. These become pack data with a "last verified" date that HR can
 * edit in Settings (enterprise plan M14); until then they live here.
 */

export interface StatutoryLink {
  title: string;
  purpose: string;
  url: string;
}

export interface StatutoryGroup {
  scheme: "EPFO" | "ESIC";
  heading: string;
  links: StatutoryLink[];
}

export const LINKS_SOURCE = "Requirements document v2.0, 17 Sep 2026";

export const EMPLOYEE_LINKS: StatutoryGroup[] = [
  {
    scheme: "EPFO",
    heading: "Provident Fund (EPFO)",
    links: [
      {
        title: "Member portal (UAN)",
        purpose: "Activate your UAN, update KYC and nominee, transfer or withdraw PF.",
        url: "https://unifiedportal-mem.epfindia.gov.in/memberinterface/",
      },
      {
        title: "Member passbook",
        purpose: "See your PF contributions and balance.",
        url: "https://passbook.epfindia.gov.in/MemberPassBook/login",
      },
      {
        title: "Employee services",
        purpose: "EPFO's guides and services for members.",
        url: "https://www.epfindia.gov.in/site_en/For_Employees.php",
      },
    ],
  },
  {
    scheme: "ESIC",
    heading: "Employees' State Insurance (ESIC)",
    links: [
      {
        title: "ESIC official website",
        purpose: "Your ESI benefits, dispensaries and e-Pehchan card.",
        url: "https://www.esic.gov.in/",
      },
    ],
  },
];

export const EMPLOYER_LINKS: StatutoryGroup[] = [
  {
    scheme: "EPFO",
    heading: "Provident Fund (EPFO)",
    links: [
      {
        title: "Employer portal",
        purpose: "Sign in as the establishment: ECR, member registration, KYC approval.",
        url: "https://unifiedportal-emp.epfindia.gov.in/epfo/",
      },
      {
        title: "Employer services",
        purpose: "EPFO's circulars, guides and services for employers.",
        url: "https://www.epfindia.gov.in/site_en/For_Employers.php",
      },
      {
        title: "Public / TRRN portal",
        purpose: "Check a challan's payment status by its TRRN.",
        url: "https://unifiedportal-emp.epfindia.gov.in/publicPortal/",
      },
    ],
  },
  {
    scheme: "ESIC",
    heading: "Employees' State Insurance (ESIC)",
    links: [
      {
        title: "Employer services",
        purpose: "Sign in as the employer: registration, monthly contribution, challans.",
        url: "https://www.esic.in/",
      },
      {
        title: "ESIC official website",
        purpose: "Notifications, rates and circulars.",
        url: "https://www.esic.gov.in/",
      },
    ],
  },
];

/** The host shown under each link, so people can see where they are going. */
export function linkHost(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

export interface GovernmentPortal {
  cat: string;
  name: string;
  tag: string;
  icon: string;
  url: string;
  desc: string;
  benefit: string;
  note: string;
  /** Shown to regular employees as well as HR/Admins. */
  employee?: boolean;
}

export const GOVERNMENT_PORTALS: GovernmentPortal[] = [
  { cat: "PF & Social Security", name: "EPFO – Main Website", tag: "Provident Fund", icon: "₹", url: "https://www.epfindia.gov.in/", desc: "Official Employees' Provident Fund Organisation information, schemes, circulars, forms and member/employer guidance.", benefit: "HR use: PF rules, circulars, forms, claim guidance and official announcements.", note: "Use the separate employer/member portals for account transactions.", employee: true },
  { cat: "PF & Social Security", name: "EPFO – Employer Portal", tag: "Employer login", icon: "🏢", url: "https://unifiedportal-emp.epfindia.gov.in/epfo/", desc: "Employer sign-in and establishment-side EPF services.", benefit: "HR use: establishment login, employee PF administration and ECR-related workflows.", note: "Requires authorised establishment credentials; protect passwords and OTPs." },
  { cat: "PF & Social Security", name: "EPFO – Member / UAN Portal", tag: "Employee self-service", icon: "👤", url: "https://unifiedportal-mem.epfindia.gov.in/memberinterface/", desc: "Member-facing EPFO services including UAN-related services, passbook/claims and member profile actions.", benefit: "HR use: direct employees to check their own UAN and member services; reduces routine HR queries.", note: "Employee authentication and registered mobile access may be required.", employee: true },
  { cat: "PF & Social Security", name: "ESIC – Official Website", tag: "Employee State Insurance", icon: "✚", url: "https://www.esic.gov.in/", desc: "Official ESIC information, notices, schemes, circulars, services and access points.", benefit: "HR use: check current ESI information, benefits, forms and official notices.", note: "For employer or insured-person transactions, use the portal links provided by ESIC.", employee: true },
  { cat: "PF & Social Security", name: "ESIC – Employer / IP Portal", tag: "Employer & insured persons", icon: "🩺", url: "https://www.esic.in/ESICInsurance1/ESICInsurancePortal/PortalLogin.aspx", desc: "ESIC insurance portal used for employer-side and insured-person related workflows.", benefit: "HR use: employee insurance registration/enrolment and employer contribution-related operations.", note: "Portal pages and login availability can change; verify links from the ESIC official website if redirected." },
  { cat: "Labour Compliance", name: "Shram Suvidha – Unified Portal", tag: "Labour law compliance", icon: "⚖", url: "https://shramsuvidha.gov.in/", desc: "Ministry of Labour & Employment platform for unified labour compliance services, registrations, licensing and returns.", benefit: "HR use: central labour registrations, establishment compliance and return filing workflows.", note: "Applicability depends on establishment type, employee strength and relevant laws." },
  { cat: "Labour Compliance", name: "Shram Suvidha – Registration", tag: "Establishment registration", icon: "▣", url: "https://registration.shramsuvidha.gov.in/", desc: "Online registration facility under applicable central labour laws, including EPFO/ESIC-related registration workflows.", benefit: "HR use: establishment registration and related common registration processes.", note: "Keep establishment PAN, address, authorised signatory and workforce information accurate." },
  { cat: "Labour Compliance", name: "Shram Suvidha – Returns", tag: "Returns & compliance", icon: "▤", url: "https://return.shramsuvidha.gov.in/", desc: "Unified Shram Suvidha return and compliance interface.", benefit: "HR use: access applicable return filing and compliance reporting services.", note: "Check the current filing calendar and applicable return requirements before submission." },
  { cat: "Labour Compliance", name: "SAMADHAN – Labour Grievances", tag: "Industrial relations", icon: "⚑", url: "https://samadhan.labour.gov.in/", desc: "Ministry of Labour & Employment grievance and dispute-related digital platform for workers and other stakeholders.", benefit: "HR use: reference for labour grievances, claims and industrial dispute-related matters.", note: "Not a substitute for internal grievance handling or legal advice." },
  { cat: "Labour Compliance", name: "Ministry of Labour & Employment", tag: "Government notifications", icon: "🇮🇳", url: "https://www.labour.gov.in/", desc: "Central ministry portal for labour schemes, laws, codes, notifications, updates and official services.", benefit: "HR use: monitor labour law changes, government schemes and official circulars.", note: "Always verify commencement dates, rules and state-specific applicability." },
  { cat: "Workplace & Grievance", name: "SHe-Box – Workplace Safety", tag: "POSH complaints", icon: "🛡", url: "https://shebox.wcd.gov.in/", desc: "Government workplace sexual-harassment complaint platform linked by the Ministry of Women & Child Development.", benefit: "HR use: awareness and access to the government complaint mechanism under the POSH framework.", note: "Maintain the organisation's Internal Committee and statutory POSH process separately." },
  { cat: "Workplace & Grievance", name: "CPGRAMS – Public Grievances", tag: "Public grievance", icon: "📨", url: "https://pgportal.gov.in/", desc: "Centralised Public Grievance Redress and Monitoring System for grievances concerning government departments and services.", benefit: "HR use: useful where an employee or organisation needs to raise a public-service grievance with a government authority.", note: "Not the company's internal HR complaint or employee disciplinary portal." },
  { cat: "Recruitment & Skills", name: "National Career Service (NCS)", tag: "Recruitment & jobs", icon: "👥", url: "https://www.ncs.gov.in/", desc: "Government employment platform connecting employers, jobseekers, counsellors and career centres.", benefit: "HR use: employer registration, candidate search, job posting and participation in job fairs; NCS states its services are free.", note: "Verify employer identity and candidate details; NCS warns users about fraudulent impersonation." },
  { cat: "Recruitment & Skills", name: "Skill India Digital Hub", tag: "Training & upskilling", icon: "🎓", url: "https://www.skillindiadigital.gov.in/", desc: "Government skilling platform for courses, certifications, skill centres, digital CVs and job/apprenticeship opportunities.", benefit: "HR use: discover training and skill-development options for employees and candidates.", note: "Course availability, eligibility and fees vary by programme/provider." },
  { cat: "Recruitment & Skills", name: "Apprenticeship India", tag: "Apprenticeship", icon: "🧑‍🏭", url: "https://www.apprenticeshipindia.gov.in/", desc: "Government apprenticeship portal for apprenticeship ecosystem and establishment/candidate workflows.", benefit: "HR use: explore apprenticeship engagement, candidate onboarding and training opportunities.", note: "Confirm current scheme rules, contract requirements and portal onboarding instructions." },
  { cat: "Recruitment & Skills", name: "Gujarat Anubandham", tag: "Gujarat employment", icon: "📍", url: "https://anubandham.gujarat.gov.in/", desc: "Gujarat employment exchange portal listed by National Career Service among state government employment portals.", benefit: "HR use: Gujarat-focused candidate/employment matching and recruitment support.", note: "State portal features and access may require employer registration." },
  { cat: "Worker Welfare", name: "e-Shram", tag: "Worker social security", icon: "🤝", url: "https://eshram.gov.in/", desc: "Ministry of Labour & Employment national database and one-stop access initiative for eligible unorganised workers and linked welfare schemes.", benefit: "HR use: reference for worker welfare awareness and relevant social-security scheme information.", note: "Not a replacement for EPFO/ESIC coverage or employee records for covered establishments." },
  { cat: "Worker Welfare", name: "PM-SYM – Pension Scheme", tag: "Unorganised workers", icon: "₹", url: "https://maandhan.in/", desc: "Government pension scheme information for eligible unorganised workers.", benefit: "HR use: share scheme information with eligible workers where relevant.", note: "Eligibility and contribution conditions apply; confirm on the official scheme portal." },
  { cat: "Identity & Documents", name: "UIDAI – Aadhaar", tag: "Identity services", icon: "🪪", url: "https://uidai.gov.in/", desc: "Official Aadhaar authority website for Aadhaar services, updates, verification information and guidance.", benefit: "HR use: direct employees to official Aadhaar services when identity/document updates are needed.", note: "Collect and process Aadhaar only where legally permitted; minimise storage and mask identifiers.", employee: true },
  { cat: "Identity & Documents", name: "MyAadhaar Portal", tag: "Aadhaar self-service", icon: "🔐", url: "https://myaadhaar.uidai.gov.in/", desc: "UIDAI resident-facing portal for Aadhaar-related online services.", benefit: "HR use: employee self-service for eligible Aadhaar profile and document tasks.", note: "Authentication may require registered mobile OTP; HR should not ask employees to disclose OTPs.", employee: true },
  { cat: "Identity & Documents", name: "Income Tax e-Filing", tag: "PAN / tax services", icon: "▧", url: "https://www.incometax.gov.in/iec/foportal/", desc: "Income Tax Department portal with PAN-related services, e-filing, verification and taxpayer services.", benefit: "HR use: official PAN verification-related guidance and tax services relevant to payroll documentation.", note: "Payroll TDS statements and Form 16 processes may also involve TRACES; access is role-specific.", employee: true },
  { cat: "Identity & Documents", name: "DigiLocker", tag: "Digital documents", icon: "📁", url: "https://www.digilocker.gov.in/", desc: "Government digital document wallet and issuer ecosystem for accessing and sharing issued documents.", benefit: "HR use: employees can share eligible digital documents rather than relying only on photocopies.", note: "Verify document issuer and consent; follow your organisation's privacy and retention policy.", employee: true },
  { cat: "Organisation Compliance", name: "GST Portal", tag: "Tax compliance", icon: "％", url: "https://www.gst.gov.in/", desc: "Official GST common portal for GST registration, returns, payments and taxpayer services.", benefit: "HR/Finance use: organisation-level tax compliance reference where relevant to vendor/payroll operations.", note: "Primarily a tax portal, not an employee HR portal." },
  { cat: "Organisation Compliance", name: "MCA – Company Services", tag: "Corporate compliance", icon: "🏛", url: "https://www.mca.gov.in/", desc: "Ministry of Corporate Affairs portal for company/LLP filings, master data and corporate compliance services.", benefit: "HR/Admin use: organisation identity and corporate filing reference for authorised teams.", note: "Use only for applicable company/LLP matters; many filings are restricted to authorised users." },
  { cat: "Organisation Compliance", name: "UMANG", tag: "Government services app", icon: "📲", url: "https://web.umang.gov.in/", desc: "Unified Mobile Application for New-age Governance, aggregating participating central and state government services.", benefit: "HR use: a convenient starting point to discover government services available to employees.", note: "Service availability differs by department and user eligibility.", employee: true },
];
