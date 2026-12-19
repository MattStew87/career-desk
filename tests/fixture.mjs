import {setTimeout as delay} from 'node:timers/promises';
import {createServer} from 'node:net';
import {once} from 'node:events';

export async function fixturePort(){
  const probe=createServer().listen(0,'127.0.0.1');
  await once(probe,'listening');
  const {port}=probe.address();
  probe.close();
  await once(probe,'close');
  return port;
}

export async function waitForDashboard(server,port){
  const deadline=Date.now()+12000;
  while(Date.now()<deadline){
    if(server.exitCode!==null||server.signalCode!==null)break;
    try{
      const response=await fetch('http://127.0.0.1:'+port+'/api/health',{
        signal:AbortSignal.timeout(800),redirect:'error'
      });
      if(response.ok&&(await response.json()).ok===true)return;
    }catch{/* The fixture can take a moment to bind. */}
    await delay(100);
  }
  throw new Error('Fixture failed its health check on port '+port);
}
