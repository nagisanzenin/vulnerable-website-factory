/** Synthetic seed content. Every person, company and vendor here is fictional. */

export const FIRST_NAMES = [
  'Amara', 'Ben', 'Carmen', 'Darius', 'Elena', 'Felix', 'Grace', 'Hiro', 'Ines', 'Jonah', 'Keira', 'Luca', 'Maya',
  'Nikhil', 'Olivia', 'Pavel', 'Quinn', 'Rosa', 'Samir', 'Tessa', 'Umar', 'Vera', 'Wes', 'Ximena', 'Yusuf', 'Zoe',
  'Adrian', 'Bianca', 'Callum', 'Divya', 'Emeka', 'Freya', 'Gabriel', 'Hana', 'Isaac', 'Julia', 'Kofi', 'Leah',
  'Mateo', 'Nadia', 'Owen', 'Priya', 'Rafael', 'Sofia', 'Tomas', 'Uma', 'Victor', 'Willa', 'Yara', 'Zane',
];

export const LAST_NAMES = [
  'Abernathy', 'Bakshi', 'Castellano', 'Delacroix', 'Eriksen', 'Fontaine', 'Gallagher', 'Haddad', 'Ibarra', 'Jensen',
  'Kowalski', 'Lindqvist', 'Mbeki', 'Navarro', 'Oyelaran', 'Petrakis', 'Quintero', 'Rahman', 'Sorensen', 'Takahashi',
  'Underwood', 'Varga', 'Whitcombe', 'Xiao', 'Yildiz', 'Zielinski', 'Achebe', 'Brennan', 'Chowdhury', 'Dubois',
  'Esposito', 'Farrow', 'Greer', 'Holloway', 'Iyer', 'Kaur', 'Lacroix', 'Moreau', 'Nakamura', 'Oduya', 'Pereira',
  'Rossi', 'Santos', 'Thornton', 'Valdez', 'Whitaker', 'Young', 'Zhou',
];

export interface OrgSeed {
  slug: string;
  name: string;
  domain: string;
  plan: 'trial' | 'business' | 'enterprise';
  dualApprovalCents: number;
  people: number;
  requests: number;
  departments: { name: string; code: string; budget: number; restricted?: boolean; titles: string[] }[];
  vendors: string[];
}

export const ORGS: OrgSeed[] = [
  {
    slug: 'halden-industrial',
    name: 'Halden Industrial',
    domain: 'halden-industrial.com',
    plan: 'enterprise',
    dualApprovalCents: 2_500_000,
    people: 34,
    requests: 260,
    departments: [
      { name: 'Operations', code: 'OPS', budget: 1_850_000_00, titles: ['Plant manager', 'Operations analyst', 'Shift supervisor', 'Maintenance planner'] },
      { name: 'Engineering', code: 'ENG', budget: 1_200_000_00, titles: ['Process engineer', 'Controls engineer', 'Engineering manager', 'Quality engineer'] },
      { name: 'Information Technology', code: 'IT', budget: 960_000_00, titles: ['IT service lead', 'Systems administrator', 'Security analyst'] },
      { name: 'Facilities', code: 'FAC', budget: 640_000_00, titles: ['Facilities coordinator', 'Site services manager'] },
      { name: 'Finance', code: 'FIN', budget: 310_000_00, titles: ['Controller', 'Accounts payable specialist', 'FP&A analyst'] },
      { name: 'People', code: 'PPL', budget: 280_000_00, titles: ['People partner', 'Talent coordinator'] },
      { name: 'Legal', code: 'LEG', budget: 520_000_00, restricted: true, titles: ['General counsel', 'Contracts manager'] },
    ],
    vendors: [
      'Ostrander Steel Supply', 'Cobalt Ridge Electrical', 'Harbor Point Safety', 'Vantage Industrial Rentals', 'Kestrel Controls',
      'Pinecrest Office Interiors', 'Lumen Field Services', 'Greywater Environmental', 'Tallis Cloud Services', 'Brightline Telecom',
      'Everett & Crane LLP', 'Summit Crane Hire', 'Fairmont Staffing Group', 'Redwell Calibration Labs', 'Anvil Fasteners Co.',
      'Clearpath Logistics', 'Quarry Lane Catering', 'Ironwood Software', 'Halcyon Training Partners', 'Marlow Print & Signage',
      'Sable Security Systems', 'Westbrook Janitorial', 'Parallax Data Services', 'Copperleaf Hydraulics', 'Oakhurst Consulting',
    ],
  },
  {
    slug: 'brightwater-health',
    name: 'Brightwater Health Partners',
    domain: 'brightwaterhealth.com',
    plan: 'business',
    dualApprovalCents: 1_500_000,
    people: 16,
    requests: 110,
    departments: [
      { name: 'Clinical Operations', code: 'CLIN', budget: 900_000_00, titles: ['Clinical operations lead', 'Nurse manager', 'Scheduling coordinator'] },
      { name: 'Revenue Cycle', code: 'RCM', budget: 240_000_00, titles: ['Billing specialist', 'Revenue cycle manager'] },
      { name: 'Information Technology', code: 'IT', budget: 420_000_00, titles: ['EHR analyst', 'IT manager'] },
      { name: 'Compliance', code: 'CMP', budget: 180_000_00, restricted: true, titles: ['Compliance officer', 'Privacy analyst'] },
    ],
    vendors: [
      'Medline Harbor Supply', 'Sterling Sterilization', 'Crestview Diagnostics', 'Northgate Linen Services', 'Apex Health IT',
      'Bayside Courier', 'Wellspring Staffing', 'Clarity Transcription', 'Summit Biomedical Repair', 'Pioneer Office Supply',
      'Juniper Compliance Advisors', 'Redfern Pharmacy Services',
    ],
  },
  {
    slug: 'corvid-freight',
    name: 'Corvid Freight',
    domain: 'corvidfreight.com',
    plan: 'business',
    dualApprovalCents: 2_000_000,
    people: 12,
    requests: 80,
    departments: [
      { name: 'Fleet', code: 'FLT', budget: 1_400_000_00, titles: ['Fleet manager', 'Dispatch lead', 'Maintenance coordinator'] },
      { name: 'Warehousing', code: 'WH', budget: 600_000_00, titles: ['Warehouse manager', 'Inventory analyst'] },
      { name: 'Finance', code: 'FIN', budget: 150_000_00, titles: ['Controller', 'Payables clerk'] },
    ],
    vendors: [
      'Roadmaster Tire & Service', 'Bluewater Fuel Cards', 'Cascade Pallet Co.', 'Ridgeline Telematics', 'Atlas Forklift Rental',
      'Harrow Insurance Brokers', 'Tidewater Cleaning', 'Granite Dock Systems', 'Falcon Route Software',
    ],
  },
  {
    slug: 'alder-finch',
    name: 'Alder & Finch Architects',
    domain: 'alderfinch.com',
    plan: 'trial',
    dualApprovalCents: 1_000_000,
    people: 5,
    requests: 18,
    departments: [{ name: 'Studio', code: 'STU', budget: 120_000_00, titles: ['Principal', 'Project architect', 'Studio manager'] }],
    vendors: ['Drafthouse Plotting', 'Linden Model Shop', 'Solace Software Licensing', 'Meadowbrook Furniture'],
  },
];

export const VENDOR_CATEGORY: Record<string, string> = {
  Steel: 'Hardware', Electrical: 'Hardware', Safety: 'Hardware', Rentals: 'Hardware', Controls: 'Hardware', Interiors: 'Facilities',
  Services: 'Professional services', Environmental: 'Professional services', Cloud: 'Software', Telecom: 'Software', LLP: 'Professional services',
  Hire: 'Logistics', Staffing: 'Professional services', Labs: 'Professional services', 'Co.': 'Hardware', Logistics: 'Logistics',
  Catering: 'Facilities', Software: 'Software', Training: 'Training', Signage: 'Marketing', Systems: 'Hardware', Janitorial: 'Facilities',
  Data: 'Software', Hydraulics: 'Hardware', Consulting: 'Professional services', Supply: 'Office supplies', Sterilization: 'Professional services',
  Diagnostics: 'Hardware', IT: 'Software', Courier: 'Logistics', Transcription: 'Professional services', Repair: 'Professional services',
  Advisors: 'Professional services', Pharmacy: 'Professional services', Cards: 'Travel', Telematics: 'Software', Rental: 'Hardware',
  Brokers: 'Professional services', Cleaning: 'Facilities', Plotting: 'Office supplies', Shop: 'Professional services', Licensing: 'Software',
  Furniture: 'Facilities', Group: 'Professional services', Partners: 'Training', Print: 'Marketing', Tire: 'Logistics',
};

export const REQUEST_TEMPLATES: Record<string, { title: string; lines: [string, number, number][] }[]> = {
  Software: [
    { title: 'Annual renewal — {vendor} subscription', lines: [['Enterprise seats (12 months)', 40, 28_000], ['Premium support', 1, 450_000]] },
    { title: 'Additional licences for {dept} team', lines: [['Named user licences', 12, 19_900]] },
    { title: 'Monitoring platform expansion', lines: [['Host licences', 60, 8_500], ['Onboarding package', 1, 300_000]] },
  ],
  Hardware: [
    { title: 'Replacement parts for line {n}', lines: [['Drive assembly', 2, 412_000], ['Bearing kit', 6, 18_500]] },
    { title: 'Safety equipment restock — Q{q}', lines: [['Cut-resistant gloves (case)', 20, 6_400], ['Safety glasses (box)', 15, 4_200], ['Hi-vis vests', 40, 1_150]] },
    { title: 'Laptops for new starters', lines: [['14" laptop, 32 GB', 6, 168_000], ['Docking station', 6, 24_900]] },
    { title: 'Sensor retrofit for cell {n}', lines: [['Vibration sensor', 24, 21_000], ['Gateway', 2, 96_000], ['Installation', 1, 380_000]] },
  ],
  'Professional services': [
    { title: 'Consulting engagement — {dept} process review', lines: [['Consultant days', 15, 185_000]] },
    { title: 'Calibration services — annual', lines: [['Instrument calibration', 48, 9_500]] },
    { title: 'Contract staffing — {dept}', lines: [['Contractor weeks', 8, 240_000]] },
  ],
  Facilities: [
    { title: 'HVAC servicing — building {n}', lines: [['Quarterly service', 1, 620_000], ['Filter replacement', 30, 4_800]] },
    { title: 'Office refit — {dept} area', lines: [['Sit-stand desks', 14, 72_000], ['Task chairs', 14, 41_000], ['Installation', 1, 150_000]] },
    { title: 'Catering for site all-hands', lines: [['Catering per head', 120, 2_400]] },
  ],
  Marketing: [
    { title: 'Trade show signage', lines: [['Banner stands', 4, 38_000], ['Printed brochures (1,000)', 3, 62_000]] },
  ],
  Travel: [
    { title: 'Fleet fuel cards top-up — {month}', lines: [['Fuel allowance', 1, 1_450_000]] },
    { title: 'Customer site visit travel', lines: [['Flights', 3, 64_000], ['Hotel nights', 6, 21_000]] },
  ],
  Training: [
    { title: 'Forklift certification — {dept}', lines: [['Trainee places', 8, 42_000]] },
    { title: 'Leadership programme cohort {n}', lines: [['Programme places', 10, 180_000]] },
  ],
  Logistics: [
    { title: 'Crane hire for shutdown week', lines: [['Crane days', 5, 320_000], ['Operator days', 5, 95_000]] },
    { title: 'Freight consolidation — {month}', lines: [['Pallet shipments', 36, 18_500]] },
  ],
  'Office supplies': [
    { title: 'Office supplies — {month}', lines: [['Paper (case)', 12, 4_600], ['Toner cartridges', 8, 11_900], ['Stationery bundle', 1, 38_000]] },
  ],
};

export const COMMENTS = [
  'Quote attached from the vendor; pricing is held until the end of the month.',
  'Can we confirm this is the same SKU we ordered last quarter?',
  'Looped in @{mention} for the technical sign-off.',
  'Budget owner is aware — this was in the **Q{q} plan**.',
  'Vendor confirmed lead time of _three weeks_ from PO.',
  'Please split the installation into a separate line so we can capitalise it.',
  'Approved in principle; waiting on the updated quote before I sign off.',
  'Delivery needs to land before the shutdown window.',
  'Is there a cheaper option that meets the spec? See [the comparison](https://example.com/specs/compare).',
  'Adding the signed statement of work for reference.',
];

export const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
