//
// Cnuas RS-485 segment for Renode.
//
// The ORV3 rack-management bus is a multi-drop RS-485 segment: the RMC is the
// master and every PSU and BBU on the shelf shares one pair of wires. Every
// node hears every frame, and only the node whose Modbus unit address matches
// answers.
//
// The RMC itself runs OpenBMC on QEMU, outside Renode. QEMU serial chardevs
// are strictly point to point, so QEMU cannot host a multi-drop segment; it can
// only provide one endpoint. This class is the segment, with one of its legs
// terminated in a TCP socket that QEMU attaches to with
//
//     -serial tcp:127.0.0.1:<port>
//
// Renode's stock UARTHub models the shared wire, but nothing in Renode can put
// a socket on it: ServerSocketTerminal binds to a single UART and is rejected
// by a hub, and a hub only delivers to recipients that belong to a machine,
// which a bare external does not. So the segment and the socket endpoint are
// the same object here, and every delivery is routed through the *recipient's*
// machine, which is what keeps the bytes inside Renode's time domain.
//
// Load it from a .resc with:
//
//     include @bmc/renode/plugins/Rs485SocketBridge.cs
//     emulation CreateRs485Segment "rs485bus" 3485
//     connector Connect sysbus.rs485 rs485bus
//
using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.UART
{
    public class Rs485Segment : IExternal, IConnectable<IUART>, IHasOwnLife, IDisposable
    {
        public Rs485Segment(int port)
        {
            this.port = port;
            nodes = new Dictionary<IUART, Node>();
            clients = new List<TcpClient>();

            listener = new TcpListener(IPAddress.Loopback, port);
            listener.Start();

            running = true;
            acceptThread = new Thread(AcceptLoop);
            acceptThread.IsBackground = true;
            acceptThread.Name = "rs485-accept-" + port;
            acceptThread.Start();
        }

        public void AttachTo(IUART uart)
        {
            lock(locker)
            {
                if(nodes.ContainsKey(uart))
                {
                    throw new RecoverableException("This UART is already on the RS-485 segment.");
                }

                IMachine machine;
                if(!EmulationManager.Instance.CurrentEmulation.TryGetMachineForPeripheral(uart, out machine))
                {
                    throw new RecoverableException(
                        "Only a UART belonging to a machine can join the RS-485 segment.");
                }

                Action<byte> handler = value => HandleNodeTransmission(uart, value);
                nodes.Add(uart, new Node(machine, handler));
                uart.CharReceived += handler;
            }
        }

        public void DetachFrom(IUART uart)
        {
            lock(locker)
            {
                Node node;
                if(!nodes.TryGetValue(uart, out node))
                {
                    throw new RecoverableException("This UART is not on the RS-485 segment.");
                }

                uart.CharReceived -= node.Handler;
                nodes.Remove(uart);
            }
        }

        public void Start()
        {
            Resume();
        }

        public void Pause()
        {
            started = false;
        }

        public void Resume()
        {
            started = true;
        }

        public bool IsPaused
        {
            get { return !started; }
        }

        public void Dispose()
        {
            running = false;

            try
            {
                listener.Stop();
            }
            catch(Exception)
            {
                // Already stopped.
            }

            lock(clientLock)
            {
                foreach(var client in clients)
                {
                    SafeClose(client);
                }
                clients.Clear();
            }
        }

        // A satellite has driven the wire. On a real segment the master and
        // every other slave see it, so the byte goes out of the socket and to
        // all the other nodes.
        private void HandleNodeTransmission(IUART sender, byte value)
        {
            if(!started)
            {
                return;
            }

            SendToSockets(value);
            DeliverToNodes(value, sender);
        }

        // The master has driven the wire. Every slave must see the frame; the
        // addressing in the Modbus payload decides which one answers.
        private void DeliverToNodes(byte value, IUART exclude)
        {
            List<KeyValuePair<IUART, Node>> recipients;
            lock(locker)
            {
                recipients = new List<KeyValuePair<IUART, Node>>(nodes);
            }

            foreach(var entry in recipients)
            {
                if(ReferenceEquals(entry.Key, exclude))
                {
                    continue;
                }

                // Routing through the recipient's machine is what registers this
                // delivery with Renode's time domain. A socket reader thread has
                // no virtual time of its own.
                entry.Value.Machine.HandleTimeDomainEvent(entry.Key.WriteChar, value, false);
            }
        }

        private void SendToSockets(byte value)
        {
            lock(clientLock)
            {
                for(var i = clients.Count - 1; i >= 0; i--)
                {
                    try
                    {
                        var stream = clients[i].GetStream();
                        stream.WriteByte(value);
                        stream.Flush();
                    }
                    catch(Exception)
                    {
                        // A master that has gone away simply drops off the bus.
                        SafeClose(clients[i]);
                        clients.RemoveAt(i);
                    }
                }
            }
        }

        private void AcceptLoop()
        {
            while(running)
            {
                TcpClient client;
                try
                {
                    client = listener.AcceptTcpClient();
                }
                catch(Exception)
                {
                    // Listener stopped, or the accept was interrupted.
                    return;
                }

                client.NoDelay = true;

                lock(clientLock)
                {
                    clients.Add(client);
                }

                var readThread = new Thread(() => ReadLoop(client));
                readThread.IsBackground = true;
                readThread.Name = "rs485-read-" + port;
                readThread.Start();
            }
        }

        private void ReadLoop(TcpClient client)
        {
            var stream = client.GetStream();
            var buffer = new byte[256];

            while(running)
            {
                int count;
                try
                {
                    count = stream.Read(buffer, 0, buffer.Length);
                }
                catch(Exception)
                {
                    break;
                }

                if(count <= 0)
                {
                    break;
                }

                if(!started)
                {
                    continue;
                }

                for(var i = 0; i < count; i++)
                {
                    DeliverToNodes(buffer[i], null);
                }
            }

            lock(clientLock)
            {
                clients.Remove(client);
            }
            SafeClose(client);
        }

        private static void SafeClose(TcpClient client)
        {
            try
            {
                client.Close();
            }
            catch(Exception)
            {
                // Nothing useful to do while tearing down.
            }
        }

        private class Node
        {
            public Node(IMachine machine, Action<byte> handler)
            {
                Machine = machine;
                Handler = handler;
            }

            public IMachine Machine { get; private set; }

            public Action<byte> Handler { get; private set; }
        }

        private readonly int port;
        private readonly TcpListener listener;
        private readonly Thread acceptThread;
        private readonly Dictionary<IUART, Node> nodes;
        private readonly List<TcpClient> clients;
        private readonly object locker = new object();
        private readonly object clientLock = new object();
        private bool running;
        private bool started;
    }
}

namespace Antmicro.Renode.Core
{
    public static class Rs485SegmentExtensions
    {
        public static void CreateRs485Segment(this Emulation emulation, string name, int port)
        {
            emulation.ExternalsManager.AddExternal(
                new Antmicro.Renode.Peripherals.UART.Rs485Segment(port), name);
        }
    }
}
