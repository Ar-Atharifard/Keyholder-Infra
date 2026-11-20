package socks

import (
	"bytes"
	"context"
	"io"
	"sync"
	"testing"
	"time"

	"github.com/xtls/xray-core/common/buf"
	"github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/session"
	"github.com/xtls/xray-core/features/policy"
	"github.com/xtls/xray-core/features/routing"
	"github.com/xtls/xray-core/transport"
)

type writerTestPolicy struct{ policy.Manager }

func (writerTestPolicy) ForLevel(uint32) policy.Session {
	return policy.Session{Timeouts: policy.Timeout{Handshake: 5 * time.Second}}
}

type concurrentResponses struct{ routing.Dispatcher }

func (concurrentResponses) DispatchLink(_ context.Context, _ net.Destination, link *transport.Link) error {
	var workers sync.WaitGroup
	errors := make(chan error, 8)
	start := make(chan struct{})
	for id := byte(1); id <= 8; id++ {
		workers.Add(1)
		go func(id byte) {
			defer workers.Done()
			<-start
			for i := 0; i < 32; i++ {
				mb := buf.MultiBuffer{
					buf.FromBytes(bytes.Repeat([]byte{id}, 32)),
					buf.FromBytes(bytes.Repeat([]byte{id}, 32)),
				}
				if err := link.Writer.WriteMultiBuffer(mb); err != nil {
					errors <- err
					return
				}
			}
		}(id)
	}
	close(start)
	workers.Wait()
	close(errors)
	for err := range errors {
		return err
	}
	return nil
}

func TestSOCKSConcurrentResponseWrites(t *testing.T) {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	done := make(chan error, 1)
	go func() {
		conn, err := listener.Accept()
		if err != nil {
			done <- err
			return
		}
		defer conn.Close()
		ctx := session.ContextWithInbound(context.Background(), &session.Inbound{
			Gateway: net.TCPDestination(net.LocalHostIP, 1080),
		})
		server := &Server{config: &ServerConfig{}, policyManager: writerTestPolicy{}}
		done <- server.Process(ctx, net.Network_TCP, conn, concurrentResponses{})
	}()
	conn, err := net.Dial("tcp", listener.Addr().String())
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetDeadline(time.Now().Add(5 * time.Second))
	// SOCKS5 greeting, then CONNECT to an arbitrary address handled by the test dispatcher.
	if _, err := conn.Write([]byte{5, 1, 0}); err != nil {
		t.Fatal(err)
	}
	reply := make([]byte, 2)
	if _, err := io.ReadFull(conn, reply); err != nil || !bytes.Equal(reply, []byte{5, 0}) {
		t.Fatalf("authentication reply %v: %v", reply, err)
	}
	if _, err := conn.Write([]byte{5, 1, 0, 1, 127, 0, 0, 1, 0, 80}); err != nil {
		t.Fatal(err)
	}
	reply = make([]byte, 10)
	if _, err := io.ReadFull(conn, reply); err != nil || reply[1] != 0 {
		t.Fatalf("CONNECT reply %v: %v", reply, err)
	}
	counts := [9]int{}
	frame := make([]byte, 64)
	for i := 0; i < 8*32; i++ {
		if _, err := io.ReadFull(conn, frame); err != nil {
			t.Fatal(err)
		}
		id := frame[0]
		if id < 1 || id > 8 || !bytes.Equal(frame, bytes.Repeat([]byte{id}, 64)) {
			t.Fatal("response frames were corrupted or interleaved")
		}
		counts[id]++
	}
	for _, count := range counts[1:] {
		if count != 32 {
			t.Fatalf("lost response frames: %v", counts)
		}
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
}
