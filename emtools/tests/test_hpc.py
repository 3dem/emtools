import os
import shutil
import tempfile
import unittest
import unittest.mock

from emtools.hpc import ClusterJob, ComputingEnv


class TestClusterJob(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='emtools_hpc_')
        self.script = os.path.join(self.tmp, 'inspect.sh')
        with open(self.script, 'w') as f:
            f.write('#!/bin/bash\n'
                    'if [ "$2" = "--json" ]; then echo "{\\"id\\": \\"$1\\"}"; '
                    'elif [ "$2" = "--fail" ]; then echo "bad job" >&2; exit 1; '
                    'else echo "job $1 text"; fi\n')
        os.chmod(self.script, 0o755)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_command(self):
        self.assertEqual(ClusterJob.command('bkill {job_id}', ' 123 '), 'bkill 123')
        self.assertEqual(ClusterJob.command('bkill {job_id}', '123[4]'), 'bkill 123[4]')
        for bad in ['', 'abc', '123; rm -rf /', '12 34', '123[x]']:
            with self.assertRaisesRegex(Exception, 'Invalid cluster job id'):
                ClusterJob.command('bkill {job_id}', bad)

    def test_inspect_json(self):
        result = ClusterJob.inspect(self.script + ' {job_id} --json', '330047105')
        self.assertEqual(result['format'], 'json')
        self.assertEqual(result['data'], {'id': '330047105'})
        self.assertEqual(result['job_id'], '330047105')
        self.assertEqual(result['command'], self.script + ' 330047105 --json')

    def test_inspect_text(self):
        result = ClusterJob.inspect(self.script + ' {job_id}', '123[4]')
        self.assertEqual(result, {'job_id': '123[4]', 'format': 'text',
                                  'text': 'job 123[4] text',
                                  'command': self.script + ' 123[4]'})

    def test_inspect_failure_adds_stderr(self):
        result = ClusterJob.inspect(self.script + ' {job_id} --fail', '1')
        self.assertEqual(result['format'], 'text')
        self.assertEqual(result['text'], 'bad job')

    def test_run(self):
        p = ClusterJob.run(self.script + ' {job_id}', '7')
        self.assertEqual(p.returncode, 0)
        self.assertEqual(p.stdout.strip(), 'job 7 text')
        with self.assertRaisesRegex(Exception, 'Could not run'):
            ClusterJob.run(os.path.join(self.tmp, 'missing') + ' {job_id}', '7')
        with self.assertRaisesRegex(Exception, 'Timeout'):
            ClusterJob.run('sleep 5 {job_id}', '1', timeout=0.2)

    def _fakeCommand(self, name, body):
        """ Fake command of the queueing system, first in the PATH. """
        path = os.path.join(self.tmp, name)
        with open(path, 'w') as f:
            f.write('#!/bin/bash\n' + body)
        os.chmod(path, 0o755)

    def test_is_active(self):
        # bjobs -noheader -o stat ID, squeue -h -o %T -j ID
        self._fakeCommand('bjobs', 'case "$4" in\n'
                          '1) echo RUN;; 2) echo PEND;; 3) echo EXIT;;\n'
                          '4) echo "Job <4> is not found" >&2;;\n'
                          '*) echo "LSF is down" >&2; exit 1;; esac\n')
        self._fakeCommand('squeue', 'case "$5" in\n'
                          '1) echo RUNNING;; 2) echo PENDING;; 3) ;;\n'
                          '4) echo "slurm_load_jobs error: Invalid job id '
                          'specified" >&2; exit 1;;\n'
                          '*) echo "Unable to contact slurm controller" >&2; '
                          'exit 1;; esac\n')
        expected = {1: True, 2: True, 3: False, 4: False, 5: None}
        with unittest.mock.patch.dict(os.environ, {'PATH': self.tmp + ':/bin:/usr/bin'}):
            self.assertEqual(ClusterJob.system(), 'LSF')
            for system in ['LSF', 'Slurm', None]:
                for jobId, active in expected.items():
                    self.assertIs(ClusterJob.is_active(jobId, system), active,
                                  msg=f"{system} job {jobId}")
            with self.assertRaisesRegex(Exception, 'Invalid cluster job id'):
                ClusterJob.is_active('1; rm -rf /')
            os.remove(os.path.join(self.tmp, 'bjobs'))
            self.assertEqual(ClusterJob.system(), 'Slurm')
            self.assertIs(ClusterJob.is_active(1), True)
            os.remove(os.path.join(self.tmp, 'squeue'))
            # No queueing system here, or its command can not be run
            self.assertIsNone(ClusterJob.system())
            self.assertIsNone(ClusterJob.is_active(1))
            self.assertIsNone(ClusterJob.is_active(1, 'LSF'))

    def test_current(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(('LSB_', 'SLURM_'))}
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            self.assertIsNone(ClusterJob.current())
            os.environ.update(LSB_JOBID='42', LSB_QUEUE='gpu',
                              LSB_HOSTS='n1 n1 n2', LSB_DJOB_NUMPROC='3')
            self.assertEqual(ClusterJob.current(),
                             {'system': 'LSF', 'job_id': '42', 'queue': 'gpu',
                              'cpus': 3, 'hosts': 'n1 n2'})


class TestComputingEnv(unittest.TestCase):

    def test_collect_and_lines(self):
        info = ComputingEnv.collect(gpu_ids=[0, 1], cpus=8)
        self.assertEqual(info['cpus'], 8)
        self.assertEqual(info['gpus'], 2)
        self.assertEqual(info['gpu_ids'], [0, 1])
        lines = ComputingEnv.lines(info)
        self.assertEqual(lines[0], 'Computing environment')
        self.assertIn('  Job CPUs (params): 8', lines)

    def test_node_indexes_cuda_order(self):
        """ Mixed GPU models (like wkst03): CUDA puts the P100s first and
        the Quadro (nvidia-smi index 0) last, the job GPU ids are CUDA ones. """
        from emtools.utils import System
        node = [{'index': '0', 'name': 'Quadro P4000', 'pci.bus_id': '00000000:18:00.0'},
                {'index': '1', 'name': 'Tesla P100', 'pci.bus_id': '00000000:3B:00.0'},
                {'index': '2', 'name': 'Tesla P100', 'pci.bus_id': '00000000:5E:00.0'}]
        cuda = ['0000:3B:00.0', '0000:5E:00.0', '0000:18:00.0']
        with unittest.mock.patch.object(System, 'cuda_bus_ids', return_value=cuda):
            self.assertEqual(ComputingEnv._node_indexes([0, 2], node, ''), ['1', '0'])
        # As if CUDA_VISIBLE_DEVICES=2,0: the driver only shows those two
        with unittest.mock.patch.object(System, 'cuda_bus_ids', return_value=cuda[2:] + cuda[:1]):
            self.assertEqual(ComputingEnv._node_indexes([1], node, '2,0'), ['1'])
        # Without the CUDA driver: only CUDA_VISIBLE_DEVICES is applied
        with unittest.mock.patch.object(System, 'cuda_bus_ids', return_value=None):
            self.assertEqual(ComputingEnv._node_indexes([1], node, '2,0'), ['0'])
            self.assertEqual(ComputingEnv._node_indexes([1], node, ''), ['1'])


if __name__ == '__main__':
    unittest.main()
