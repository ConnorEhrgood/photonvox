/** The second way out for 911 (Platform > 911 and a site's page): one organization in every state, one that has none. */
const WHY_HTC = "Hickory Telephone may only reach the 911 center of its own area, so it can't be anybody's second way out until it has confirmed which areas its 911 calls reach."
const way = (number, leads = false) => ({ carrier: 'telnyx', carrier_label: 'Telnyx', number, leads })
const line = (path, site, name, number, more) => ({ path, site, name, number, address: '100 Main St, Asheville, NC 28801', second: null, live: null, waiting: false, problems: [], choices: [], ...more })
const choice = (number, problem = null) => ({ number, carrier: 'telnyx', carrier_label: 'Telnyx', problem })

export const ways911Fixtures = () => ({
  '/platform/911-ways': [200, {
    carriers: [{ key: 'htc', label: 'Hickory Telephone', test: null, why_not: WHY_HTC }, { key: 'telnyx', label: 'Telnyx', test: '933', why_not: null }],
    organizations: [
      { tenant_id: 't1', organization: 'Cedar Works', published: true, held: true, first: { carrier: 'htc', carrier_label: 'Hickory Telephone' }, after_s: 6, lines: [
        line('sites.s1', 'Main office', '', '+17245550100', { second: way('+18285550150'), live: way('+18285550150'), choices: [choice('+18285550150')] }),
        line('users.elevator', 'Main office', 'Elevator', '+17245550123', { second: way('+18285550151', true), waiting: true, choices: [choice('+18285550151')] }),
        line('sites.s2', 'Annex', '', '+17245550110', { address: '7 Annex Way, Asheville, NC 28801', choices: [choice('+18285550152'),
          choice('+18285550153', '+18285550153 is not registered for 911 at this site’s address. Register it on Number stock and wait for “911 ready”.')] })] },
      { tenant_id: 't3', organization: 'Elm Street Dental', published: true, held: false, first: { carrier: 'telnyx', carrier_label: 'Telnyx' }, after_s: 6, lines: [
        line('sites.s9', 'Elm Street', '', '+18285550160', { address: null })] }] }],
})

/** GET /tenants/{id}/emergency with the ways out the phones have now. */
export const twoWays = (emergency) => ({ '/tenants/t1/emergency': [200, { ...emergency, ways: [
  { site_id: 's1', name: '', ways: [{ carrier: 'Hickory Telephone', number: '+17245550100' }, { carrier: 'Telnyx', number: '+18285550150' }], after_s: 6 },
  { site_id: 's1', name: 'Elevator', ways: [{ carrier: 'Telnyx', number: '+18285550151' }, { carrier: 'Hickory Telephone', number: '+17245550123' }], after_s: 6 },
  { site_id: 's2', name: '', ways: [{ carrier: 'Hickory Telephone', number: '+17245550110' }], after_s: 6 }] }] })
