// Entering many people at once (components/PeopleTable.tsx): the setup wizard's last step and Users → Import users, in the states a person meets.
const site = (id, slug, name) => ({ id, slug, name, address: '', timezone: 'America/New_York' })
const FIRST = ['Ada', 'Ben', 'Cora', 'Dev', 'Elle', 'Finn', 'Gail', 'Hugo', 'Iris', 'Joel', 'Kira', 'Liam', 'Mona']
const LAST = ['Front', 'Archer', 'Bishop', 'Cole', 'Dunn', 'Ellis', 'Frost', 'Grant', 'Hale', 'Ives', 'Jacobs', 'Knight', 'Lowe']
/** A sheet as Excel puts it on the clipboard: a heading, 25 people, and a column PhotonVox has no use for. Two rows need attention. */
export const SHEET = [['Full Name', 'Email', 'Ext.', 'Department'],
  ...Array.from({ length: 25 }, (_, i) => {
    const [first, last] = [FIRST[i % 13], LAST[(i * 5 + Math.floor(i / 13)) % 13]]
    return [`${first} ${last}`, i === 6 ? 'gail.frost@cedarworks' : `${first}.${last}@cedarworks.example`.toLowerCase(), i === 11 ? '911' : String(200 + i), i % 2 ? 'Sales' : 'Shop']
  })].map((r) => r.join('\t')).join('\r\n') + '\r\n'

export function peopleFixtures(ps) {
  const oneSite = { '/tenants/t1/sites': [200, [site('s1', 'cw-main', 'Main office')]] }
  const wizard = { '/tenants/t1/phone-system': [200, { ...ps, status: 'new', published_version: null, draft: { version: 1 } }], '/tenants/t1/phone-system/versions': [200, []],
    '/tenants/t1/emergency': [200, { locations: [], numbers: [], requests: [] }], '/tenants/t1/numbers': [200, [{ number: '+17245550100', carrier: 'htc' }]],
    'POST /tenants/t1/sites/s1/emergency-locations': [201, { id: 'l1', key: 'main', status: 'pending' }] }
  const toPeople = ['Set up from a template', ['fill', 'Street', '1 Mill Road'], ['fill', 'City', 'Asheville'], ['fill', 'State', 'NC'], ['fill', 'ZIP code', '28801'], 'Next',
    ['select', 'Main number', '+17245550100'], 'Next']
  // Typed as a person would: Tab along the row, Enter for the next one (the first name has the focus when the step opens).
  const three = [['type', 'Ada Front', '{Tab}', '{Tab}', 'ada@cedarworks.example', '{Enter}', 'Ben Office', '{Enter}', 'Cora Shipping', '{Tab}', '{Tab}', 'cora@cedarworks.example']]
  const wrong = [['type', 'Ada Front', '{Tab}', '{Tab}', 'ada@cedarworks.example', '{Enter}', 'Ben Office', '{Tab}', '911', '{Enter}', 'Cora Shipping', '{Tab}', '{Tab}', 'cora@cedarworks']]
  const A = '/org/cedar-works/overview'
  const U = '/org/cedar-works/users'
  return [
    ['people-empty', A, 'owner', toPeople, {}, { ...wizard, ...oneSite }],
    ['people-three', A, 'owner', [...toPeople, ...three], {}, { ...wizard, ...oneSite }],
    ['people-removed', A, 'owner', [...toPeople, ...three, 'Remove Ben Office'], {}, { ...wizard, ...oneSite }],
    ['people-errors', A, 'owner', [...toPeople, ...wrong, 'Fix 1 row that needs attention', ['wait', 200]], {}, { ...wizard, ...oneSite }],
    ['people-paste', A, 'owner', [...toPeople, ['paste', 'Name, row 1', SHEET], ['wait', 200]], {}, { ...wizard, ...oneSite }],
    ['people-sites', A, 'owner', [...toPeople, ...three, ['select', 'Site, row 2', 's2'], ['wait', 1200]], {}, wizard],
    // Beside people who are there already: an extension and a direct number that are taken, an email two people share, a site there is not.
    ['people-import', U, 'owner', ['Import users', ['paste', 'Name, row 1', 'Dee Newhire\t102\tada@example.com\t(724) 555-0123\nEli Porter\t\teli@cedarworks.example\t\tWarehouse\nFay Shop'], ['wait', 200]], {},
      { '/tenants/t1/phone-system': [200, { ...ps, draft: { ...ps.draft, numbers: { ...ps.draft.numbers, '+17245550124': { site: 's1', open: { group: 'everyone' } } } } }] }],
  ]
}
