// Starts the real LGPSM backend (its built dist/) against a throw-away database, for the contract tests only.
//
//   node backend_fixture.js <backend folder>      with NODE_ENV=test, ATLAS_URL, JWT_SECRET, JWT_REFRESH_SECRET in the environment
//
// NODE_ENV=test makes the backend skip its .env file, and the tests pass no provider credentials, so nothing leaves this machine.
// Prints one line of JSON (address, tokens, ids) when it is ready, and runs until it is stopped.
'use strict';
const path = require('path');

const backend = process.argv[2];
const database = process.env.ATLAS_URL || '';
if (!backend || process.env.NODE_ENV !== 'test' || !/^mongodb:\/\/(127\.0\.0\.1|localhost)[:/].*\/lgpsm_contract_\w+$/.test(database)) {
  console.error('Refusing to run: needs NODE_ENV=test and a local lgpsm_contract_* database.');
  process.exit(1);
}
const built = (name) => require(path.join(backend, 'dist', name));
const mongoose = require(require.resolve('mongoose', { paths: [backend] }));

(async () => {
  const app = built('app').default;
  const { User } = built('models/User');
  const { Category } = built('models/Category');
  const { generateAccessToken } = built('utils/token');
  await mongoose.connect(database);

  const account = (fullName, role, extra = {}) => User.create({ fullName, email: `${fullName.split(' ')[0].toLowerCase()}@contract.test`, role, isActive: true, passwordHash: 'unused', ...extra });
  const admin = await account('Chitra Admin', 'ADMIN');
  const organizer = await account('Asha Organizer', 'ORGANIZER', { customRatePerInvitee: 2.5, phone: '9876500000', profile: { organizationType: 'ORGANIZATION', organizationName: 'Soil Trust' } });
  const staff = await account('Dev Staff', 'SYSTEM_USER', { createdBy: organizer._id });
  // made by an administrator and not yet verified: the backend refuses to create events for this account's own requests
  const newcomer = await account('Farid Newcomer', 'ORGANIZER', { adminCreated: true });
  const corporate = await Category.create({ name: 'Corporate', subcategories: [{ name: 'Conference' }, { name: 'Retired kind', isActive: false }] });
  await Category.create({ name: 'Social', subcategories: [{ name: 'Wedding' }, { name: 'Meetup' }] });
  await Category.create({ name: 'Hidden', isActive: false });

  const server = app.listen(0, '127.0.0.1', () => {
    const token = (u) => generateAccessToken(String(u._id), u.role);
    process.stdout.write(`${JSON.stringify({
      ready: true,
      url: `http://127.0.0.1:${server.address().port}`,
      tokens: { admin: token(admin), organizer: token(organizer), staff: token(staff), newcomer: token(newcomer) },
      organizerId: String(organizer._id),
      corporateId: String(corporate._id),
    })}\n`);
  });
  const stop = () => server.close(() => mongoose.connection.db.dropDatabase().then(() => mongoose.disconnect()).finally(() => process.exit(0)));
  process.on('SIGTERM', stop);
  process.on('SIGINT', stop);
})().catch((error) => { console.error(error.message); process.exit(1); });
